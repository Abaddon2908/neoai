"""Менеджер моделей: установка из каталога, импорт с диска, загрузки с паузой/возобновлением,
проверка SHA-256, удаление, проверка обновлений."""
from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

import httpx

from . import catalog
from .config import Settings
from .db import Database, new_id
from .events import bus

KIND_DIRS = {
    "llm": "llm", "vision": "llm", "embedding": "embedding",
    "image": "comfy/checkpoints", "lora": "comfy/loras", "vae": "comfy/vae",
    "controlnet": "comfy/controlnet", "upscale": "comfy/upscale_models",
    "stt": "stt", "tts": "tts", "rembg": "rembg",
}
SAFE_EXT = {".gguf", ".safetensors", ".onnx", ".json", ".txt", ".bin", ".model"}
PICKLE_EXT = {".ckpt", ".pt", ".pth"}
LARGE_DOWNLOAD_MB = 6000  # выше — только с явным подтверждением
USER_AGENT = "NeoAI/0.1 (local model manager)"


class DownloadError(RuntimeError):
    pass


def human_mb(b: int | float) -> float:
    return round(b / 2**20, 1)


def sha256_file(path: Path, chunk: int = 4 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


class ModelManager:
    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db
        self.jobs: dict[str, dict] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._remote_cache: dict[str, tuple[float, list[dict]]] = {}
        # незавершённые загрузки прошлых сессий
        for job in db.kv_get("download_jobs", []) or []:
            if job.get("state") not in ("done", "cancelled"):
                job["state"] = "paused"
                job["speed_bps"] = 0
                self.jobs[job["id"]] = job

    # ------------------------------------------------------------ установленные
    def installed(self, kind: str | None = None) -> list[dict]:
        rows = self.db.query("SELECT * FROM installed_models ORDER BY created_at")
        out = []
        for r in rows:
            r["files"] = json.loads(r["files"])
            r["meta"] = json.loads(r["meta"] or "{}")
            r["present"] = all(Path(f).exists() for f in r["files"])
            r["size_bytes"] = sum(Path(f).stat().st_size for f in r["files"] if Path(f).exists())
            if kind is None or r["kind"] == kind or (kind == "llm" and r["kind"] == "vision"):
                out.append(r)
        return out

    def get_installed(self, model_id: str) -> dict | None:
        for m in self.installed():
            if m["id"] == model_id:
                return m
        return None

    def register(self, name: str, kind: str, files: list[str], catalog_id: str | None = None,
                 meta: dict | None = None, model_id: str | None = None) -> dict:
        mid = model_id or catalog_id or new_id()[:12]
        self.db.execute(
            "INSERT OR REPLACE INTO installed_models(id,name,kind,files,catalog_id,meta,created_at) VALUES(?,?,?,?,?,?,?)",
            (mid, name, kind, json.dumps(files), catalog_id, json.dumps(meta or {}, ensure_ascii=False), time.time()),
        )
        bus.publish("models_changed")
        return self.get_installed(mid)  # type: ignore[return-value]

    def delete(self, model_id: str) -> None:
        m = self.get_installed(model_id)
        if not m:
            raise KeyError(model_id)
        root = self.settings.models_dir.resolve()
        for f in m["files"]:
            p = Path(f)
            # удаляем только файлы внутри папки моделей; импортированные «по ссылке» не трогаем
            if p.exists() and root in p.resolve().parents and not m["meta"].get("linked"):
                p.unlink()
        if m["catalog_id"] and m["kind"] in ("llm", "vision", "embedding", "stt", "tts"):
            d = self.settings.models_dir / KIND_DIRS[m["kind"]] / m["id"]
            if d.exists() and root in d.resolve().parents:
                shutil.rmtree(d, ignore_errors=True)
        self.db.execute("DELETE FROM installed_models WHERE id=?", (model_id,))
        bus.publish("models_changed")

    def import_local(self, path: str, kind: str | None = None, copy: bool = False, name: str | None = None) -> dict:
        """Импорт скачанной пользователем модели. По умолчанию — по ссылке (без копирования)."""
        src = Path(path).expanduser()
        if not src.exists() or not src.is_file():
            raise FileNotFoundError(f"Файл не найден: {src}")
        ext = src.suffix.lower()
        meta: dict[str, Any] = {"imported": True, "linked": not copy}
        if ext in PICKLE_EXT:
            meta["warning"] = ("Формат pickle (.ckpt/.pt/.pth) может содержать исполняемый код. "
                               "ComfyUI загружает такие файлы в безопасном режиме (weights_only), "
                               "но предпочтительнее safetensors.")
        elif ext not in SAFE_EXT:
            raise ValueError(f"Неподдерживаемый формат модели: {ext}")
        if ext == ".gguf":
            from .gguf_meta import summarize

            info = summarize(src)  # заодно проверяет корректность файла
            meta["gguf"] = info
            if kind is None:
                kind = "embedding" if info.get("pooling") is not None and not info["has_chat_template"] else "llm"
                if info.get("is_mmproj"):
                    raise ValueError("Это файл проектора (mmproj). Импортируйте основную модель и укажите проектор отдельно.")
        elif kind is None:
            kind = {".onnx": "tts"}.get(ext, "image")
        if kind not in KIND_DIRS:
            raise ValueError(f"Неизвестный тип модели: {kind}")
        dest = src
        if copy:
            ddir = self.settings.models_dir / KIND_DIRS[kind]
            ddir.mkdir(parents=True, exist_ok=True)
            dest = ddir / src.name
            shutil.copy2(src, dest)
        elif kind in ("image", "lora", "vae", "controlnet", "upscale"):
            # ComfyUI читает модели только из своих папок — создаём ссылку или копию
            ddir = self.settings.models_dir / KIND_DIRS[kind]
            ddir.mkdir(parents=True, exist_ok=True)
            dest = ddir / src.name
            if not dest.exists():
                try:
                    os.link(src, dest)  # жёсткая ссылка — без дублирования места (тот же диск)
                except OSError:
                    shutil.copy2(src, dest)
                    meta["linked"] = False
        return self.register(name or src.stem, kind, [str(dest)], meta=meta)

    # ----------------------------------------------------------------- каталог
    def catalog_view(self, hw_snapshot: dict) -> list[dict]:
        installed = {m["catalog_id"] for m in self.installed() if m["catalog_id"]}
        out = []
        for e in catalog.CATALOG:
            item = dict(e)
            item["installed"] = e["id"] in installed
            item["compat"] = catalog.compatibility(e, hw_snapshot.get("gpus", []), hw_snapshot.get("ram_total_mb", 0))
            job = next((j for j in self.jobs.values() if j["entry_id"] == e["id"] and j["state"] != "done"), None)
            item["job"] = self._job_public(job) if job else None
            out.append(item)
        return out

    @property
    def hf_endpoint(self) -> str:
        return (self.settings.get("hf_endpoint") or "https://huggingface.co").rstrip("/")

    def _headers(self) -> dict:
        h = {"User-Agent": USER_AGENT}
        tok = self.settings.get("hf_token")
        if tok:
            h["Authorization"] = f"Bearer {tok}"
        return h

    async def _list_tree(self, repo: str) -> list[dict]:
        """Полный список файлов репозитория (API Hugging Face отдаёт его постранично)."""
        out: list[dict] = []
        url: str | None = f"{self.hf_endpoint}/api/models/{repo}/tree/main?recursive=true&expand=false"
        async with httpx.AsyncClient(timeout=30, headers=self._headers(), follow_redirects=True) as c:
            pages = 0
            while url and pages < 200:
                r = await c.get(url)
                if r.status_code in (401, 403):
                    raise DownloadError("Репозиторий требует авторизации: укажите токен Hugging Face в настройках")
                if r.status_code == 404:
                    raise DownloadError(f"Репозиторий {repo} не найден у источника")
                r.raise_for_status()
                out += [x for x in r.json() if x.get("type") == "file"]
                nxt = r.links.get("next", {}).get("url")
                url = nxt if nxt and nxt.startswith("http") else (self.hf_endpoint + nxt if nxt else None)
                pages += 1
        return out

    async def _head_file(self, repo: str, path: str) -> dict:
        """Размер и SHA-256 одного файла без получения списка всего репозитория."""
        url = f"{self.hf_endpoint}/{repo}/resolve/main/{path}"
        async with httpx.AsyncClient(timeout=30, headers=self._headers(), follow_redirects=False) as c:
            r = await c.head(url)
            if r.status_code in (401, 403):
                raise DownloadError("Файл требует авторизации: укажите токен Hugging Face в настройках")
            if r.status_code == 404:
                raise DownloadError(f"В репозитории {repo} не найден файл {path}")
            if r.status_code >= 400:
                r.raise_for_status()
        size = r.headers.get("x-linked-size") or r.headers.get("content-length")
        etag = (r.headers.get("x-linked-etag") or r.headers.get("etag") or "").strip('"').removeprefix("W/").strip('"')
        sha = etag if len(etag) == 64 and all(ch in "0123456789abcdef" for ch in etag.lower()) else None
        entry: dict = {"type": "file", "path": path, "size": int(size) if size and size.isdigit() else None}
        if sha:
            entry["lfs"] = {"oid": sha, "size": entry["size"]}
        else:
            entry["oid"] = etag or None
        return entry

    async def resolve_files(self, entry: dict) -> list[dict]:
        """Определяет реальные файлы, размеры и SHA-256 у источника."""
        src = entry["source"]
        if src["type"] == "url":
            return [{"url": f["url"], "rel": f["path"], "size": f.get("size"), "sha256": f.get("sha256")}
                    for f in src["files"]]
        repo = src["repo"]
        wild = lambda p: any(ch in p for ch in "*?[")  # noqa: E731
        need_tree = any(wild(p) for p in src["include"]) or bool(src.get("mmproj"))
        tree: list[dict] = []
        if need_tree:
            cached = self._remote_cache.get(repo)
            if cached and time.time() - cached[0] < 600:
                tree = cached[1]
            else:
                tree = await self._list_tree(repo)
                self._remote_cache[repo] = (time.time(), tree)
        else:
            # точные пути: запрашиваем каждый файл напрямую (в больших репозиториях список файлов огромный)
            for pat in src["include"]:
                tree.append(await self._head_file(repo, pat))
        files = []
        patterns = list(src["include"])
        for pat in patterns:
            matches = [t for t in tree if fnmatch.fnmatch(t["path"].lower(), pat.lower())
                       or fnmatch.fnmatch(t["path"].split("/")[-1].lower(), pat.lower())]
            # для GGUF берём одну модель (или все части одной многофайловой модели)
            if pat.endswith(".gguf") and matches:
                matches.sort(key=lambda t: t["path"])
                first = matches[0]["path"]
                if "-00001-of-" in first:
                    stem = first.split("-00001-of-")[0]
                    matches = [m for m in matches if m["path"].startswith(stem)]
                else:
                    matches = [matches[0]]
            if not matches:
                raise DownloadError(f"В репозитории {repo} не найден файл по шаблону {pat}")
            files += matches
        if src.get("mmproj"):
            mm = [t for t in tree if fnmatch.fnmatch(t["path"].split("/")[-1].lower(), src["mmproj"].lower())]
            if mm:
                mm.sort(key=lambda t: t.get("size", 0))  # самый компактный проектор
                files.append({**mm[0], "mmproj": True})
        out = []
        seen = set()
        for t in files:
            if t["path"] in seen:
                continue
            seen.add(t["path"])
            lfs = t.get("lfs") or {}
            out.append({
                "url": f"{self.hf_endpoint}/{repo}/resolve/main/{t['path']}",
                "rel": t["path"].split("/")[-1],
                "size": lfs.get("size") or t.get("size"),
                "sha256": lfs.get("oid") if lfs else None,
                "mmproj": bool(t.get("mmproj")),
                "remote_oid": lfs.get("oid") or t.get("oid"),
            })
        return out

    async def plan(self, entry_id: str) -> dict:
        entry = catalog.get(entry_id)
        if not entry:
            raise KeyError(entry_id)
        files = await self.resolve_files(entry)
        total = sum(f["size"] or 0 for f in files)
        free = shutil.disk_usage(self.settings.models_dir).free
        return {"entry_id": entry_id, "files": files, "total_bytes": total, "total_mb": human_mb(total),
                "needs_confirmation": total > LARGE_DOWNLOAD_MB * 2**20 or bool(entry.get("large")),
                "disk_free_mb": human_mb(free), "enough_space": free > total * 1.05}

    # ---------------------------------------------------------------- загрузки
    async def start_download(self, entry_id: str, confirmed: bool = False) -> dict:
        existing = next((j for j in self.jobs.values()
                         if j["entry_id"] == entry_id and j["state"] in ("queued", "downloading", "verifying", "paused")), None)
        if existing:
            if existing["state"] == "paused":
                return self.resume(existing["id"])
            return self._job_public(existing)
        plan = await self.plan(entry_id)
        if plan["needs_confirmation"] and not confirmed:
            return {"needs_confirmation": True, **plan}
        if not plan["enough_space"]:
            raise DownloadError(f"Недостаточно места на диске: нужно {plan['total_mb']} МБ, свободно {plan['disk_free_mb']} МБ")
        entry = catalog.get(entry_id)
        assert entry
        ddir = self.settings.models_dir / KIND_DIRS[entry["kind"]]
        if entry["kind"] in ("llm", "vision", "embedding", "stt", "tts"):
            ddir = ddir / entry["id"]
        ddir.mkdir(parents=True, exist_ok=True)
        job = {
            "id": new_id()[:12], "entry_id": entry_id, "name": entry["name"], "kind": entry["kind"],
            "state": "queued", "error": None, "speed_bps": 0, "started_at": time.time(),
            "files": [{**f, "dest": str(ddir / f["rel"]), "done": 0} for f in plan["files"]],
            "total": plan["total_bytes"], "downloaded": 0,
        }
        self.jobs[job["id"]] = job
        self._persist()
        self._spawn(job)
        return self._job_public(job)

    def _spawn(self, job: dict) -> None:
        self._tasks[job["id"]] = asyncio.create_task(self._run(job))

    def pause(self, job_id: str) -> dict:
        job = self.jobs[job_id]
        t = self._tasks.pop(job_id, None)
        if t:
            t.cancel()
        job["state"] = "paused"
        job["speed_bps"] = 0
        self._persist()
        bus.publish("download", job=self._job_public(job))
        return self._job_public(job)

    def resume(self, job_id: str) -> dict:
        job = self.jobs[job_id]
        if job["state"] in ("paused", "error"):
            job["state"] = "queued"
            job["error"] = None
            self._spawn(job)
        return self._job_public(job)

    def cancel(self, job_id: str) -> None:
        job = self.jobs.pop(job_id, None)
        t = self._tasks.pop(job_id, None)
        if t:
            t.cancel()
        if job:
            for f in job["files"]:
                part = Path(f["dest"] + ".part")
                if part.exists():
                    part.unlink()
            job["state"] = "cancelled"
            bus.publish("download", job=self._job_public(job))
        self._persist()

    def list_jobs(self) -> list[dict]:
        return [self._job_public(j) for j in self.jobs.values()]

    def _job_public(self, job: dict | None) -> dict | None:
        if job is None:
            return None
        total = job.get("total") or 0
        done = sum(f["done"] for f in job["files"])
        eta = (total - done) / job["speed_bps"] if job.get("speed_bps") and total else None
        return {k: job[k] for k in ("id", "entry_id", "name", "kind", "state", "error", "speed_bps", "total")} | {
            "downloaded": done, "progress": round(done / total, 4) if total else None, "eta_s": eta,
            "files": [{"rel": f["rel"], "size": f["size"], "done": f["done"]} for f in job["files"]],
        }

    def _persist(self) -> None:
        self.db.kv_set("download_jobs", [j for j in self.jobs.values() if j["state"] != "done"])

    async def _run(self, job: dict) -> None:
        job["state"] = "downloading"
        bus.publish("download", job=self._job_public(job))
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(60, read=120), headers=self._headers(),
                                         follow_redirects=True) as client:
                for f in job["files"]:
                    await self._download_file(client, job, f)
            job["state"] = "verifying"
            bus.publish("download", job=self._job_public(job))
            for f in job["files"]:
                dest = Path(f["dest"])
                if f.get("sha256") and len(f["sha256"]) == 64:
                    digest = await asyncio.to_thread(sha256_file, dest)
                    if digest != f["sha256"]:
                        dest.unlink(missing_ok=True)
                        f["done"] = 0
                        raise DownloadError(f"Контрольная сумма не совпала для {f['rel']} — файл удалён, повторите загрузку")
            self._finish_install(job)
            job["state"] = "done"
            bus.notify(f"Модель «{job['name']}» установлена", "success")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            job["state"] = "error"
            job["error"] = str(e)
            bus.notify(f"Ошибка загрузки «{job['name']}»: {e}", "error")
        finally:
            job["speed_bps"] = 0
            self._persist()
            bus.publish("download", job=self._job_public(job))
            self._tasks.pop(job["id"], None)

    async def _download_file(self, client: httpx.AsyncClient, job: dict, f: dict) -> None:
        dest = Path(f["dest"])
        if dest.exists() and f.get("size") and dest.stat().st_size == f["size"]:
            f["done"] = f["size"]
            return
        part = Path(str(dest) + ".part")
        pos = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={pos}-"} if pos else {}
        async with client.stream("GET", f["url"], headers=headers) as r:
            if r.status_code == 416:  # уже скачан полностью
                pos = part.stat().st_size
            else:
                if r.status_code == 200 and pos:
                    pos = 0  # сервер не поддерживает докачку — начинаем заново
                if r.status_code not in (200, 206):
                    if r.status_code in (401, 403):
                        raise DownloadError("Доступ запрещён: модель требует принятия лицензии или токен Hugging Face")
                    raise DownloadError(f"HTTP {r.status_code} при загрузке {f['rel']}")
                if not f.get("size"):
                    cl = r.headers.get("content-length")
                    if cl:
                        f["size"] = pos + int(cl)
                        job["total"] = sum(x["size"] or 0 for x in job["files"])
                mode = "ab" if pos else "wb"
                last_t, last_b, last_pub = time.monotonic(), pos, 0.0
                with part.open(mode) as out:
                    async for chunk in r.aiter_bytes(1 << 20):
                        out.write(chunk)
                        pos += len(chunk)
                        f["done"] = pos
                        now = time.monotonic()
                        if now - last_t >= 1.0:
                            job["speed_bps"] = int((pos - last_b) / (now - last_t))
                            last_t, last_b = now, pos
                        if now - last_pub >= 0.5:
                            last_pub = now
                            bus.publish("download", job=self._job_public(job))
        if f.get("size") and part.stat().st_size != f["size"]:
            raise DownloadError(f"Файл {f['rel']} скачан не полностью — нажмите «Продолжить»")
        os.replace(part, dest)
        f["done"] = dest.stat().st_size

    def _finish_install(self, job: dict) -> None:
        entry = catalog.get(job["entry_id"]) or {}
        files = [f["dest"] for f in job["files"] if not f.get("mmproj")]
        meta: dict[str, Any] = {"family": entry.get("family"), "tags": entry.get("tags", []),
                                "oids": {f["rel"]: f.get("remote_oid") for f in job["files"]}}
        mm = [f["dest"] for f in job["files"] if f.get("mmproj")]
        if mm:
            meta["mmproj"] = mm[0]
        if entry.get("kind") in ("stt", "tts"):
            meta["dir"] = str(Path(files[0]).parent)
        if entry.get("turbo"):
            meta["turbo"] = True
        self.register(entry.get("name", job["name"]), entry.get("kind", job["kind"]), files + mm,
                      catalog_id=job["entry_id"], meta=meta)

    async def check_updates(self) -> list[dict]:
        """Сравнивает хеши установленных файлов с текущими в источнике."""
        out = []
        for m in self.installed():
            entry = catalog.get(m["catalog_id"] or "")
            oids = m["meta"].get("oids")
            if not entry or not oids or entry["source"]["type"] != "hf":
                continue
            try:
                self._remote_cache.pop(entry["source"]["repo"], None)
                remote = await self.resolve_files(entry)
            except Exception as e:  # noqa: BLE001
                out.append({"id": m["id"], "name": m["name"], "status": "error", "error": str(e)})
                continue
            changed = [f["rel"] for f in remote if oids.get(f["rel"]) and oids[f["rel"]] != f.get("remote_oid")]
            new_files = [f["rel"] for f in remote if f["rel"] not in oids]
            out.append({"id": m["id"], "name": m["name"],
                        "status": "update" if changed or new_files else "current", "changed": changed + new_files})
        return out
