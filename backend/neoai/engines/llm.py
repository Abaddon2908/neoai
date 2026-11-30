"""Языковой ИИ: управление процессом llama-server (llama.cpp) и потоковая генерация.

Также поддерживается Ollama, если он установлен у пользователя (модели с префиксом «ollama:»).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

from ..events import bus
from ..gguf_meta import summarize
from ..hardware import hardware, no_window
from ..optimizer import HwView, LlamaParams, optimize_llm, reduce_after_oom
from .coordinator import coordinator

OOM_PATTERNS = re.compile(
    r"(out of memory|cudaMalloc failed|failed to allocate|ErrorOutOfDeviceMemory|"
    r"unable to allocate|CUDA error: out of memory|failed to load model|ggml_backend_cuda_buffer_type_alloc_buffer)",
    re.I,
)
OLLAMA_URL = os.environ.get("NEOAI_OLLAMA_URL", "http://127.0.0.1:11434")


def free_port(preferred: int | None = None) -> int:
    if preferred:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", preferred))
                return preferred
            except OSError:
                pass
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class EngineError(RuntimeError):
    pass


class LlamaServer:
    """Один процесс llama-server."""

    def __init__(self, exe: Path, label: str):
        self.exe = exe
        self.label = label
        self.proc: subprocess.Popen | None = None
        self.port: int | None = None
        self.log: deque[str] = deque(maxlen=400)
        self._help: str | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def help_text(self) -> str:
        if self._help is None:
            try:
                r = subprocess.run([str(self.exe), "--help"], capture_output=True, text=True, timeout=30, **no_window())
                self._help = r.stdout + r.stderr
            except Exception:
                self._help = ""
        return self._help

    def supports(self, flag: str) -> bool:
        return re.search(rf"(^|[\s,]){re.escape(flag)}([\s,=]|$)", self.help_text(), re.M) is not None

    def build_args(self, model: Path, p: LlamaParams, mmproj: Path | None = None, embedding: bool = False,
                   alias: str | None = None) -> list[str]:
        a = [str(self.exe), "-m", str(model), "--host", "127.0.0.1", "--port", str(self.port),
             "-c", str(p.ctx_size), "-ngl", str(p.n_gpu_layers), "-b", str(p.batch_size), "-ub", str(p.ubatch_size),
             "--parallel", str(p.parallel)]
        if p.threads:
            a += ["-t", str(p.threads)]
        if alias:
            a += ["--alias", alias]
        if embedding:
            a += ["--embedding"] if self.supports("--embedding") else ["--embeddings"]
        else:
            if self.supports("--jinja"):
                a.append("--jinja")
            if self.supports("--reasoning-format"):
                a += ["--reasoning-format", "deepseek"]
        if mmproj:
            a += ["--mmproj", str(mmproj)]
        help_ = self.help_text()
        if p.flash_attn in ("on", "off"):
            if re.search(r"--flash-attn\s+\[?on\|off", help_) or re.search(r"-fa,\s+--flash-attn\s+\[", help_):
                a += ["-fa", p.flash_attn]
            elif p.flash_attn == "on" and self.supports("--flash-attn"):
                a.append("-fa")
        if p.kv_cache_type != "f16" and self.supports("--cache-type-k"):
            a += ["--cache-type-k", p.kv_cache_type, "--cache-type-v", p.kv_cache_type]
        if not p.mmap and self.supports("--no-mmap"):
            a.append("--no-mmap")
        if p.mlock and self.supports("--mlock"):
            a.append("--mlock")
        if self.supports("--no-webui"):
            a.append("--no-webui")
        if self.supports("--metrics"):
            a.append("--metrics")
        return a

    async def start(self, args_fn, env: dict[str, str], timeout: float = 600) -> None:
        await self.stop()
        self.port = free_port()
        args = args_fn()
        self.log.clear()
        self.log.append("$ " + " ".join(args))
        self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     env={**os.environ, **env}, **no_window())
        import threading

        threading.Thread(target=self._pump, daemon=True, name=f"pump-{self.label}").start()
        t0 = time.monotonic()
        async with httpx.AsyncClient(timeout=5) as c:
            while time.monotonic() - t0 < timeout:
                if self.proc.poll() is not None:
                    await asyncio.sleep(0.3)
                    raise EngineError(self.tail())
                try:
                    r = await c.get(self.base_url + "/health")
                    if r.status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.4)
        await self.stop()
        raise EngineError("Превышено время ожидания запуска llama-server")

    def _pump(self) -> None:
        proc = self.proc
        if not proc or not proc.stdout:
            return
        for raw in iter(proc.stdout.readline, b""):
            self.log.append(raw.decode("utf-8", errors="replace").rstrip())

    def tail(self, n: int = 40) -> str:
        return "\n".join(list(self.log)[-n:])

    async def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                await asyncio.to_thread(self.proc.wait, 15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


class LLMEngine:
    def __init__(self, runtime_mgr, model_mgr, settings):
        self.runtimes = runtime_mgr
        self.models = model_mgr
        self.settings = settings
        self.server: LlamaServer | None = None
        self.embed_server: LlamaServer | None = None
        self.current: dict | None = None  # {"model_id", "params", "meta", "loaded_at"}
        self.embed_model: str | None = None
        self.stats: dict[str, Any] = {"last_tps": None, "last_prompt_tps": None, "last_latency_s": None,
                                      "last_tokens": None}
        self._load_lock = asyncio.Lock()

    # ---------------------------------------------------------------- статус
    def status(self) -> dict:
        cur = self.current
        return {
            "loaded": bool(cur and self.server and self.server.running()),
            "model_id": cur["model_id"] if cur else None,
            "model_name": cur.get("name") if cur else None,
            "params": cur["params"].to_dict() if cur else None,
            "pid": self.server.proc.pid if self.server and self.server.proc else None,
            "process_rss_mb": _rss_mb(self.server.proc.pid) if self.server and self.server.running() else None,
            "embedding_model": self.embed_model,
            "stats": self.stats,
        }

    def logs(self) -> str:
        return self.server.tail(200) if self.server else ""

    # ------------------------------------------------------------- загрузка
    async def ensure_loaded(self, model_id: str, want_ctx: int | None = None) -> dict:
        if model_id.startswith("ollama:"):
            return {"model_id": model_id, "engine": "ollama"}
        async with self._load_lock:
            cur = self.current
            if cur and cur["model_id"] == model_id and self.server and self.server.running():
                if not want_ctx or cur["params"].ctx_size >= min(want_ctx, cur["meta"].get("n_ctx_train") or want_ctx):
                    return cur
            return await self._load(model_id, want_ctx)

    async def _load(self, model_id: str, want_ctx: int | None) -> dict:
        m = self.models.get_installed(model_id)
        if not m:
            raise EngineError(f"Модель {model_id} не установлена")
        exe = self.runtimes.llama_server_path()
        if not exe:
            raise EngineError("Движок llama.cpp не установлен. Откройте «Настройки → Движки» или мастер первого запуска.")
        model_path = Path(m["files"][0])
        if not model_path.exists():
            raise EngineError(f"Файл модели не найден: {model_path}")
        meta = await asyncio.to_thread(summarize, model_path)
        mmproj = Path(m["meta"]["mmproj"]) if m["meta"].get("mmproj") else None
        snap = hardware.snapshot()
        hw = HwView.from_snapshot(snap)
        profile = self.settings.get("performance_profile")
        device = self.settings.get("devices.llm") or "auto"
        params = optimize_llm(meta, hw, profile, self.settings.get("custom_profile"), device, want_ctx)
        if mmproj:
            params.est_vram_mb += int(mmproj.stat().st_size / 2**20 * 1.2) if params.n_gpu_layers else 0
        if self.current:
            await self.unload()
        released = await coordinator.acquire("llm", params.gpu_index, params.est_vram_mb)
        self.server = self.server if self.server and self.server.exe == exe else LlamaServer(exe, "llm")
        bus.publish("llm_status", state="loading", model=m["name"], params=params.to_dict())
        attempt = 0
        while True:
            attempt += 1
            env = self._device_env(params)
            try:
                await self.server.start(lambda: self.server.build_args(model_path, params, mmproj, alias=model_id), env)
                break
            except EngineError as e:
                text = str(e)
                if OOM_PATTERNS.search(text) and attempt < 8:
                    reduced = reduce_after_oom(params)
                    if reduced is None:
                        raise EngineError("Недостаточно памяти даже при минимальных параметрах:\n" + text[-800:]) from e
                    params = reduced
                    bus.notify(f"Нехватка видеопамяти — параметры снижены ({params.notes[-1]}), повторная загрузка…",
                               "warning")
                    continue
                raise EngineError("Не удалось запустить модель:\n" + text[-1500:]) from e
        self.current = {"model_id": model_id, "name": m["name"], "params": params, "meta": meta,
                        "loaded_at": time.time(), "vision": bool(mmproj), "released": released}
        coordinator.register("llm", params.gpu_index if params.n_gpu_layers else None, params.est_vram_mb,
                             self.unload, f"языковая модель {m['name']}")
        bus.publish("llm_status", state="ready", model=m["name"], params=params.to_dict())
        return self.current

    def _device_env(self, p: LlamaParams) -> dict[str, str]:
        if p.device == "cpu" or p.n_gpu_layers == 0:
            return {"CUDA_VISIBLE_DEVICES": "-1", "GGML_VK_VISIBLE_DEVICES": ""}
        if p.gpu_index is not None:
            return {"CUDA_VISIBLE_DEVICES": str(p.gpu_index), "GGML_VK_VISIBLE_DEVICES": str(p.gpu_index)}
        return {}

    async def unload(self) -> None:
        if self.server:
            await self.server.stop()
        if self.current:
            bus.publish("llm_status", state="unloaded", model=self.current.get("name"))
        self.current = None
        coordinator.unregister("llm")

    # ------------------------------------------------------------ генерация
    async def chat_stream(self, model_id: str, messages: list[dict], *, temperature: float = 0.7,
                          max_tokens: int | None = None, tools: list[dict] | None = None,
                          extra: dict | None = None, want_ctx: int | None = None) -> AsyncIterator[dict]:
        """Поток событий: {'type': 'delta'|'reasoning'|'tool_calls'|'done', ...}"""
        if model_id.startswith("ollama:"):
            base = OLLAMA_URL + "/v1"
            model_name = model_id.split(":", 1)[1]
        else:
            await self.ensure_loaded(model_id, want_ctx)
            assert self.server
            base = self.server.base_url + "/v1"
            model_name = model_id
        body: dict[str, Any] = {"model": model_name, "messages": messages, "stream": True, "temperature": temperature}
        if not model_id.startswith("ollama:"):
            body["stream_options"] = {"include_usage": True}
        if max_tokens:
            body["max_tokens"] = max_tokens
        if tools:
            body["tools"] = tools
        if extra:
            body.update(extra)
        t0 = time.monotonic()
        first_token_at = None
        n_tokens = 0
        tool_acc: dict[int, dict] = {}
        timings = None
        finish = None
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, read=600)) as c:
            async with c.stream("POST", base + "/chat/completions", json=body) as r:
                if r.status_code != 200:
                    err = (await r.aread()).decode("utf-8", "replace")
                    if OOM_PATTERNS.search(err) and not model_id.startswith("ollama:"):
                        await self._handle_runtime_oom()
                    raise EngineError(f"Ошибка генерации ({r.status_code}): {err[:600]}")
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if "error" in obj:
                        raise EngineError(str(obj["error"]))
                    timings = obj.get("timings") or timings
                    for ch in obj.get("choices") or []:
                        d = ch.get("delta") or {}
                        if ch.get("finish_reason"):
                            finish = ch["finish_reason"]
                        if d.get("reasoning_content"):
                            first_token_at = first_token_at or time.monotonic()
                            n_tokens += 1
                            yield {"type": "reasoning", "text": d["reasoning_content"]}
                        if d.get("content"):
                            first_token_at = first_token_at or time.monotonic()
                            n_tokens += 1
                            yield {"type": "delta", "text": d["content"]}
                        for tc in d.get("tool_calls") or []:
                            acc = tool_acc.setdefault(tc.get("index", 0), {"id": None, "name": "", "arguments": ""})
                            acc["id"] = tc.get("id") or acc["id"]
                            fn = tc.get("function") or {}
                            acc["name"] += fn.get("name") or ""
                            acc["arguments"] += fn.get("arguments") or ""
        elapsed = time.monotonic() - t0
        gen_time = (time.monotonic() - first_token_at) if first_token_at else None
        if timings:
            self.stats.update(last_tps=round(timings.get("predicted_per_second") or 0, 2),
                              last_prompt_tps=round(timings.get("prompt_per_second") or 0, 2),
                              last_tokens=timings.get("predicted_n"))
        elif gen_time and n_tokens > 1:
            self.stats.update(last_tps=round(n_tokens / gen_time, 2), last_tokens=n_tokens)
        self.stats["last_latency_s"] = round(elapsed, 2)
        bus.publish("llm_stats", **self.stats)
        if tool_acc:
            yield {"type": "tool_calls", "calls": [tool_acc[i] for i in sorted(tool_acc)]}
        yield {"type": "done", "finish_reason": finish, "stats": dict(self.stats)}

    async def complete(self, model_id: str, messages: list[dict], **kw) -> str:
        out = []
        async for ev in self.chat_stream(model_id, messages, **kw):
            if ev["type"] == "delta":
                out.append(ev["text"])
        return "".join(out)

    async def _handle_runtime_oom(self) -> None:
        cur = self.current
        if not cur:
            return
        reduced = reduce_after_oom(cur["params"])
        if reduced:
            bus.notify(f"Нехватка видеопамяти во время генерации — перезапуск с параметрами: {reduced.notes[-1]}", "warning")
            mid = cur["model_id"]
            await self.unload()
            await self._load(mid, reduced.ctx_size)

    # --------------------------------------------------------------- эмбеддинги
    async def ensure_embedding(self) -> bool:
        models = self.models.installed("embedding")
        if not models:
            return False
        m = models[0]
        if self.embed_server and self.embed_server.running() and self.embed_model == m["id"]:
            return True
        exe = self.runtimes.llama_server_path()
        if not exe:
            return False
        self.embed_server = LlamaServer(exe, "embedding")
        meta = await asyncio.to_thread(summarize, Path(m["files"][0]))
        p = LlamaParams(device="cpu", n_gpu_layers=0, ctx_size=min(8192, meta.get("n_ctx_train") or 2048),
                        batch_size=2048, ubatch_size=2048, threads=max(1, (os.cpu_count() or 4) // 2))
        dev = self.settings.get("devices.embedding") or "cpu"
        if dev.startswith("gpu"):
            p.n_gpu_layers = 999
            p.device = dev
        await self.embed_server.start(lambda: self.embed_server.build_args(Path(m["files"][0]), p, embedding=True,
                                                                           alias=m["id"]),
                                      {"CUDA_VISIBLE_DEVICES": "-1"} if p.n_gpu_layers == 0 else {})
        self.embed_model = m["id"]
        return True

    async def embed(self, texts: list[str]) -> list[list[float]] | None:
        if not await self.ensure_embedding():
            return None
        assert self.embed_server
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=300) as c:
            for i in range(0, len(texts), 32):
                r = await c.post(self.embed_server.base_url + "/v1/embeddings",
                                 json={"input": texts[i:i + 32], "model": self.embed_model})
                r.raise_for_status()
                data = sorted(r.json()["data"], key=lambda d: d["index"])
                out += [d["embedding"] for d in data]
        return out

    async def shutdown(self) -> None:
        await self.unload()
        if self.embed_server:
            await self.embed_server.stop()


async def ollama_models() -> list[dict]:
    try:
        async with httpx.AsyncClient(timeout=1.5) as c:
            r = await c.get(OLLAMA_URL + "/api/tags")
            r.raise_for_status()
            return [{"id": "ollama:" + m["name"], "name": f"{m['name']} (Ollama)", "kind": "llm",
                     "size_bytes": m.get("size"), "engine": "ollama", "present": True,
                     "meta": {"details": m.get("details", {})}} for m in r.json().get("models", [])]
    except Exception:
        return []


def _rss_mb(pid: int) -> int | None:
    try:
        import psutil

        return int(psutil.Process(pid).memory_info().rss / 2**20)
    except Exception:
        return None


IS_WINDOWS = sys.platform == "win32"
