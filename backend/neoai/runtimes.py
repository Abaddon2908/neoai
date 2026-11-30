"""Установка и обновление вычислительных движков: llama.cpp (llama-server) и ComfyUI.

Сборка выбирается по фактическому оборудованию:
* Blackwell (CC 12.x, RTX 50) — CUDA ≥ 12.8 (сборки 12.4 не содержат ядер sm_120);
* Turing/Ampere/Ada (CC 7.5–8.9) — самая новая CUDA, поддерживаемая драйвером;
* старые GPU (CC < 7.5) — CUDA 12.x (CUDA 13 их не поддерживает);
* нет NVIDIA — Vulkan/CPU.
Предыдущая рабочая версия сохраняется для отката.
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx

from .config import Settings
from .db import Database
from .events import bus
from .hardware import no_window

LLAMA_REPO = "ggml-org/llama.cpp"
LLAMA_ASSET_RX = r"^llama-.*-bin-(win|ubuntu)-.*\.(zip|tar\.gz)$"
COMFY_ASSET_RX = r"(?i)^comfyui_windows_portable.*\.7z$"
COMFY_REPO = "comfyanonymous/ComfyUI"
GH_API = "https://api.github.com"
GH_WEB = "https://github.com"

# минимальная версия драйвера (CUDA driver API) для каждой линейки CUDA
CUDA_DRIVER_MIN = {(12, 4): (12, 4), (12, 6): (12, 6), (12, 8): (12, 8), (13, 0): (13, 0), (13, 1): (13, 1)}


def _ver(s: str | None) -> tuple[int, int] | None:
    if not s:
        return None
    m = re.match(r"(\d+)\.(\d+)", s)
    return (int(m.group(1)), int(m.group(2))) if m else None


def select_llama_assets(assets: list[str], platform: str, cc: str | None, cuda_driver: str | None,
                        variant: str = "auto") -> dict:
    """Выбирает архивы llama.cpp. Возвращает {'main': name, 'extra': [names], 'variant': str, 'reason': str}."""
    names = list(assets)
    if platform == "win":
        cuda = {}
        for n in names:
            m = re.match(r"llama-.*-bin-win-cuda-?(\d+)\.(\d+)-x64\.zip$", n)
            if m:
                cuda[(int(m.group(1)), int(m.group(2)))] = n
        vulkan = next((n for n in names if re.match(r"llama-.*-bin-win-vulkan-x64\.zip$", n)), None)
        cpu = next((n for n in names if re.match(r"llama-.*-bin-win-cpu-x64\.zip$", n)), None) or \
            next((n for n in names if re.match(r"llama-.*-bin-win-(avx2|noavx)-x64\.zip$", n)), None)
    else:
        cuda = {}
        vulkan = next((n for n in names if re.match(r"llama-.*-bin-ubuntu-vulkan-x64\.(zip|tar\.gz)$", n)), None)
        cpu = next((n for n in names if re.match(r"llama-.*-bin-ubuntu-x64\.(zip|tar\.gz)$", n)), None)

    def cudart_for(v: tuple[int, int]) -> list[str]:
        return [n for n in names if re.match(rf"cudart-llama-bin-win-cuda-?{v[0]}\.{v[1]}-x64\.zip$", n)]

    if variant == "cpu" or (variant == "auto" and not cc):
        if cpu:
            return {"main": cpu, "extra": [], "variant": "cpu", "reason": "NVIDIA GPU не обнаружена — сборка для CPU"}
    if variant == "vulkan" and vulkan:
        return {"main": vulkan, "extra": [], "variant": "vulkan", "reason": "Выбрана сборка Vulkan"}
    ccv = _ver(cc) or (0, 0)
    drv = _ver(cuda_driver) or (99, 9)
    usable = []
    for v, n in cuda.items():
        if drv < CUDA_DRIVER_MIN.get(v, v):
            continue  # драйвер слишком старый для этой CUDA
        if ccv >= (12, 0) and v < (12, 8):
            continue  # Blackwell требует CUDA 12.8+
        if ccv < (7, 5) and v >= (13, 0):
            continue  # CUDA 13 не поддерживает Maxwell/Pascal/Volta
        usable.append(v)
    if usable:
        best = max(usable)
        return {"main": cuda[best], "extra": cudart_for(best), "variant": f"cuda-{best[0]}.{best[1]}",
                "reason": f"CUDA {best[0]}.{best[1]} для GPU с CC {cc}"}
    if vulkan:
        why = ("драйвер NVIDIA устарел — обновите драйвер для ускорения CUDA" if cuda else "CUDA-сборка недоступна")
        return {"main": vulkan, "extra": [], "variant": "vulkan", "reason": f"Vulkan: {why}"}
    if cpu:
        return {"main": cpu, "extra": [], "variant": "cpu", "reason": "Подходящая GPU-сборка не найдена — CPU"}
    raise RuntimeError("В релизе llama.cpp не найдено подходящих сборок для этой системы")


def parse_release_feed(xml: str) -> list[str]:
    """Теги релизов из ленты releases.atom (по порядку, новые первыми)."""
    from urllib.parse import unquote

    tags = []
    for m in re.finditer(r'href="[^"]*/releases/tag/([^"]+)"', xml):
        t = unquote(m.group(1))
        if t not in tags:
            tags.append(t)
    return tags


def parse_expanded_assets(html: str, repo: str, tag: str) -> list[dict]:
    """Список файлов релиза со страницы expanded_assets."""
    from urllib.parse import unquote

    out, seen = [], set()
    for m in re.finditer(rf'href="(/{re.escape(repo)}/releases/download/[^"]+)"', html, re.I):
        path = m.group(1)
        name = unquote(path.rsplit("/", 1)[-1])
        if name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "browser_download_url": GH_WEB + path, "size": None, "digest": None})
    return out


def select_comfy_asset(assets: list[str], cuda_driver: str | None) -> str | None:
    portable = [n for n in assets if n.lower().startswith("comfyui_windows_portable") and n.endswith(".7z")
                and "amd" not in n.lower() and "intel" not in n.lower()]
    if not portable:
        return None
    drv = _ver(cuda_driver) or (99, 9)

    def cu(n: str) -> tuple[int, int] | None:
        m = re.search(r"cu(\d{2})(\d)", n)
        return (int(m.group(1)), int(m.group(2))) if m else None

    candidates = []
    for n in portable:
        v = cu(n) or (12, 8)  # «nvidia» без суффикса — основная сборка (cu128+)
        if drv >= v:
            candidates.append((v, -len(n), n))
    if not candidates:
        return None
    return max(candidates)[2]


class RuntimeManager:
    def __init__(self, settings: Settings, db: Database, resources_dir: Path | None = None):
        self.settings = settings
        self.db = db
        self.resources_dir = resources_dir or Path(os.environ.get("NEOAI_RESOURCES", "")) or None
        self.busy: dict[str, str] = {}

    @property
    def state(self) -> dict:
        return self.db.kv_get("runtimes", {}) or {}

    def _save_state(self, st: dict) -> None:
        self.db.kv_set("runtimes", st)

    # ------------------------------------------------------------- llama.cpp
    def llama_server_path(self) -> Path | None:
        env = os.environ.get("NEOAI_LLAMA_SERVER")
        if env and Path(env).exists():
            return Path(env)
        st = self.state.get("llama", {})
        active = st.get("active")
        if active:
            d = self.settings.runtimes_dir / "llama.cpp" / active
            exe = _find_exe(d, "llama-server")
            if exe:
                return exe
        found = shutil.which("llama-server")
        return Path(found) if found else None

    def comfy_dir(self) -> Path | None:
        env = os.environ.get("NEOAI_COMFY_DIR")
        if env and (Path(env) / "main.py").exists():
            return Path(env)
        active = self.state.get("comfy", {}).get("active")
        if active:
            d = self.settings.runtimes_dir / "comfyui" / active
            for cand in (d / "ComfyUI_windows_portable" / "ComfyUI", d / "ComfyUI"):
                if (cand / "main.py").exists():
                    return cand
        return None

    def comfy_python(self) -> list[str] | None:
        d = self.comfy_dir()
        if not d:
            return None
        emb = d.parent / "python_embeded" / ("python.exe" if sys.platform == "win32" else "python")
        if emb.exists():
            return [str(emb), "-s"]
        py = os.environ.get("NEOAI_COMFY_PYTHON")
        return [py] if py else [sys.executable]

    def status(self) -> dict:
        st = self.state
        return {
            "llama": {"installed": self.llama_server_path() is not None, "path": str(self.llama_server_path() or ""),
                      **st.get("llama", {})},
            "comfy": {"installed": self.comfy_dir() is not None, "path": str(self.comfy_dir() or ""),
                      **st.get("comfy", {})},
            "busy": self.busy,
        }

    async def _gh_release(self, repo: str, tag: str | None = None, asset_pattern: str | None = None) -> dict:
        """Релиз с нужными сборками.

        Релиз, отмеченный как «последний», может быть служебным (у llama.cpp — без архивов),
        поэтому без явного тега просматриваются последние релизы и берётся первый,
        где есть архив, подходящий под asset_pattern.
        Сначала используется API GitHub; если он недоступен (лимит 60 запросов в час на IP —
        у провайдеров и VPN его часто исчерпывают другие пользователи), читаются обычные
        страницы github.com, на которые этот лимит не распространяется.
        """
        rx = re.compile(asset_pattern) if asset_pattern else None

        def fits(rel: dict) -> bool:
            names = [a["name"] for a in rel.get("assets", [])]
            return bool(names) and (rx is None or any(rx.search(n) for n in names))

        try:
            return await self._gh_release_api(repo, tag, fits)
        except (httpx.HTTPError, RuntimeError) as api_err:
            try:
                return await self._gh_release_html(repo, tag, fits)
            except Exception as html_err:  # noqa: BLE001
                raise RuntimeError(f"Не удалось получить релизы {repo} с GitHub: {api_err}; {html_err}") from html_err

    async def _gh_release_api(self, repo: str, tag: str | None, fits) -> dict:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "NeoAI"}
        async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers=headers) as c:
            if tag:
                r = await c.get(f"{GH_API}/repos/{repo}/releases/tags/{tag}")
                r.raise_for_status()
                return r.json()
            r = await c.get(f"{GH_API}/repos/{repo}/releases", params={"per_page": 30})
            r.raise_for_status()
            releases = [x for x in r.json() if not x.get("draft")]
        for rel in releases:
            if fits(rel):
                return rel
        raise RuntimeError(f"В последних релизах {repo} не найдено подходящих сборок")

    async def _gh_release_html(self, repo: str, tag: str | None, fits) -> dict:
        headers = {"User-Agent": "Mozilla/5.0 NeoAI"}
        async with httpx.AsyncClient(timeout=30, follow_redirects=True, headers=headers) as c:
            if tag:
                tags = [tag]
            else:
                feed = await c.get(f"{GH_WEB}/{repo}/releases.atom")
                feed.raise_for_status()
                tags = parse_release_feed(feed.text)
            for t in tags[:15]:
                page = await c.get(f"{GH_WEB}/{repo}/releases/expanded_assets/{t}")
                if page.status_code != 200:
                    continue
                rel = {"tag_name": t, "assets": parse_expanded_assets(page.text, repo, t)}
                if fits(rel):
                    return rel
        raise RuntimeError(f"На странице релизов {repo} не найдено подходящих сборок")

    async def check_llama_update(self, gpu: dict | None, cuda_driver: str | None) -> dict:
        rel = await self._gh_release(LLAMA_REPO, asset_pattern=LLAMA_ASSET_RX)
        names = [a["name"] for a in rel.get("assets", [])]
        plat = "win" if sys.platform == "win32" else "linux"
        sel = select_llama_assets(names, plat, (gpu or {}).get("compute_capability"), cuda_driver,
                                  self.settings.get("runtime.llama_variant") or "auto")
        cur = self.state.get("llama", {}).get("active")
        return {"latest": rel["tag_name"], "current": cur, "update_available": cur != rel["tag_name"], **sel}

    async def install_llama(self, gpu: dict | None, cuda_driver: str | None, tag: str | None = None) -> dict:
        if "llama" in self.busy:
            raise RuntimeError("Установка llama.cpp уже выполняется")
        self.busy["llama"] = "Получение списка сборок"
        try:
            rel = await self._gh_release(LLAMA_REPO, tag, LLAMA_ASSET_RX)
            assets = {a["name"]: a for a in rel.get("assets", [])}
            plat = "win" if sys.platform == "win32" else "linux"
            sel = select_llama_assets(list(assets), plat, (gpu or {}).get("compute_capability"), cuda_driver,
                                      self.settings.get("runtime.llama_variant") or "auto")
            version = f"{rel['tag_name']}-{sel['variant']}"
            target = self.settings.runtimes_dir / "llama.cpp" / version
            tmp = target.with_name(version + ".tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            for name in [sel["main"], *sel["extra"]]:
                a = assets[name]
                self.busy["llama"] = f"Загрузка {name}"
                arc = tmp / name
                await _download(a["browser_download_url"], arc, a.get("size"), label=f"llama.cpp: {name}",
                                digest=a.get("digest"))
                _safe_extract_zip(arc, tmp)
                arc.unlink()
            exe = _find_exe(tmp, "llama-server")
            if not exe:
                raise RuntimeError("В архиве не найден llama-server")
            self.busy["llama"] = "Проверка работоспособности"
            res = await asyncio.to_thread(subprocess.run, [str(exe), "--version"], capture_output=True, text=True,
                                          timeout=60, **no_window())
            if res.returncode != 0:
                raise RuntimeError(f"llama-server не запускается: {res.stderr[-500:]}")
            shutil.rmtree(target, ignore_errors=True)
            tmp.rename(target)
            st = self.state
            prev = st.get("llama", {}).get("active")
            st["llama"] = {"active": version, "previous": prev if prev != version else st.get("llama", {}).get("previous"),
                           "variant": sel["variant"], "reason": sel["reason"], "version_output": (res.stdout + res.stderr)[-300:]}
            self._save_state(st)
            bus.notify(f"llama.cpp {version} установлен ({sel['reason']})", "success")
            return st["llama"]
        finally:
            self.busy.pop("llama", None)

    async def install_llama_local(self, paths: list[str]) -> dict:
        """Установка llama.cpp из архивов, скачанных пользователем вручную (основной + cudart)."""
        if "llama" in self.busy:
            raise RuntimeError("Установка llama.cpp уже выполняется")
        files = [Path(p) for p in paths]
        for f in files:
            if not f.is_file() or f.suffix.lower() != ".zip":
                raise RuntimeError(f"Нужны ZIP-архивы llama.cpp, получено: {f.name}")
        main = next((f for f in files if re.match(r"llama-.*-bin-", f.name)), None)
        if not main:
            raise RuntimeError("Не найден основной архив вида llama-bXXXX-bin-win-….zip")
        m = re.match(r"llama-(b\d+)-bin-(?:win|ubuntu)-(.+?)-x64\.zip$", main.name)
        version = f"{m.group(1)}-{m.group(2)}" if m else f"local-{int(time.time())}"
        variant = m.group(2) if m else "local"
        self.busy["llama"] = "Распаковка"
        try:
            target = self.settings.runtimes_dir / "llama.cpp" / version
            tmp = target.with_name(version + ".tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            for f in files:
                await asyncio.to_thread(_safe_extract_zip, f, tmp)
            exe = _find_exe(tmp, "llama-server")
            if not exe:
                raise RuntimeError("В архиве не найден llama-server")
            self.busy["llama"] = "Проверка работоспособности"
            res = await asyncio.to_thread(subprocess.run, [str(exe), "--version"], capture_output=True, text=True,
                                          timeout=60, **no_window())
            if res.returncode != 0:
                raise RuntimeError("llama-server не запускается. Для сборок CUDA нужен и второй архив cudart-llama-bin-…zip "
                                   f"той же версии CUDA. {res.stderr[-300:]}")
            shutil.rmtree(target, ignore_errors=True)
            tmp.rename(target)
            st = self.state
            prev = st.get("llama", {}).get("active")
            st["llama"] = {"active": version, "previous": prev if prev != version else st.get("llama", {}).get("previous"),
                           "variant": variant, "reason": "установлено из файла", "version_output": (res.stdout + res.stderr)[-300:]}
            self._save_state(st)
            bus.notify(f"llama.cpp {version} установлен из файла", "success")
            return st["llama"]
        finally:
            self.busy.pop("llama", None)

    async def install_comfy_local(self, path: str) -> dict:
        """Установка ComfyUI из портативного архива .7z, скачанного вручную."""
        if "comfy" in self.busy:
            raise RuntimeError("Установка ComfyUI уже выполняется")
        arc = Path(path)
        if not arc.is_file() or arc.suffix.lower() != ".7z" or "comfyui" not in arc.name.lower():
            raise RuntimeError("Нужен архив ComfyUI_windows_portable_….7z")
        version = f"local-{time.strftime('%Y%m%d-%H%M%S')}"
        self.busy["comfy"] = "Распаковка (несколько минут)"
        try:
            target = self.settings.runtimes_dir / "comfyui" / version
            tmp = target.with_name(version + ".tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            await asyncio.to_thread(self._extract_7z, arc, tmp)
            if not any((d / "main.py").exists() for d in (tmp / "ComfyUI_windows_portable" / "ComfyUI", tmp / "ComfyUI")):
                shutil.rmtree(tmp, ignore_errors=True)
                raise RuntimeError("В архиве не найден ComfyUI (main.py)")
            shutil.rmtree(target, ignore_errors=True)
            tmp.rename(target)
            st = self.state
            prev = st.get("comfy", {}).get("active")
            st["comfy"] = {"active": version, "previous": prev, "asset": arc.name}
            self._save_state(st)
            bus.notify("ComfyUI установлен из файла", "success")
            return st["comfy"]
        finally:
            self.busy.pop("comfy", None)

    def rollback(self, component: str) -> dict:
        st = self.state
        c = st.get(component, {})
        prev = c.get("previous")
        if not prev:
            raise RuntimeError("Нет предыдущей версии для отката")
        sub = "llama.cpp" if component == "llama" else "comfyui"
        if not (self.settings.runtimes_dir / sub / prev).exists():
            raise RuntimeError("Файлы предыдущей версии не найдены")
        c["previous"], c["active"] = c.get("active"), prev
        st[component] = c
        self._save_state(st)
        bus.notify(f"Выполнен откат {component} на {prev}", "info")
        return c

    def cleanup_old(self, component: str) -> list[str]:
        """Удаляет версии, кроме активной и предыдущей."""
        sub = "llama.cpp" if component == "llama" else "comfyui"
        c = self.state.get(component, {})
        keep = {c.get("active"), c.get("previous")}
        removed = []
        base = self.settings.runtimes_dir / sub
        if base.exists():
            for d in base.iterdir():
                if d.is_dir() and d.name not in keep:
                    shutil.rmtree(d, ignore_errors=True)
                    removed.append(d.name)
        return removed

    # ---------------------------------------------------------------- ComfyUI
    async def install_comfy(self, cuda_driver: str | None, tag: str | None = None) -> dict:
        if sys.platform != "win32":
            raise RuntimeError("Автоустановка ComfyUI поддерживается в Windows. В Linux укажите NEOAI_COMFY_DIR.")
        if "comfy" in self.busy:
            raise RuntimeError("Установка ComfyUI уже выполняется")
        self.busy["comfy"] = "Получение списка сборок"
        try:
            rel = await self._gh_release(COMFY_REPO, tag, COMFY_ASSET_RX)
            assets = {a["name"]: a for a in rel.get("assets", [])}
            name = select_comfy_asset(list(assets), cuda_driver)
            if not name:
                raise RuntimeError("Не найдена подходящая портативная сборка ComfyUI (проверьте драйвер NVIDIA)")
            a = assets[name]
            version = rel["tag_name"]
            target = self.settings.runtimes_dir / "comfyui" / version
            tmp = target.with_name(version + ".tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            arc = tmp / name
            self.busy["comfy"] = f"Загрузка {name}"
            await _download(a["browser_download_url"], arc, a.get("size"), label=f"ComfyUI: {name}", digest=a.get("digest"))
            self.busy["comfy"] = "Распаковка"
            await asyncio.to_thread(self._extract_7z, arc, tmp)
            arc.unlink()
            shutil.rmtree(target, ignore_errors=True)
            tmp.rename(target)
            st = self.state
            prev = st.get("comfy", {}).get("active")
            st["comfy"] = {"active": version, "previous": prev if prev != version else None, "asset": name}
            self._save_state(st)
            bus.notify(f"ComfyUI {version} установлен", "success")
            return st["comfy"]
        finally:
            self.busy.pop("comfy", None)

    def _extract_7z(self, arc: Path, dest: Path) -> None:
        seven = None
        if self.resources_dir:
            for cand in ("7zr.exe", "7za.exe", "7z.exe"):
                if (Path(self.resources_dir) / cand).exists():
                    seven = Path(self.resources_dir) / cand
                    break
        seven = seven or (Path(shutil.which("7z")) if shutil.which("7z") else None)
        if seven:
            r = subprocess.run([str(seven), "x", "-y", f"-o{dest}", str(arc)], capture_output=True, text=True,
                               **no_window())
            if r.returncode != 0:
                raise RuntimeError(f"Ошибка распаковки: {r.stderr[-400:]}")
            return
        try:
            import py7zr  # type: ignore
        except ImportError as e:
            raise RuntimeError("Не найден распаковщик 7-Zip") from e
        with py7zr.SevenZipFile(arc) as z:
            z.extractall(dest)


def _find_exe(root: Path, name: str) -> Path | None:
    if not root.exists():
        return None
    exe_name = name + (".exe" if sys.platform == "win32" else "")
    for p in root.rglob(exe_name):
        if p.is_file():
            if sys.platform != "win32":
                p.chmod(p.stat().st_mode | stat.S_IXUSR)
            return p
    return None


def _safe_extract_zip(arc: Path, dest: Path) -> None:
    dest = dest.resolve()
    with zipfile.ZipFile(arc) as z:
        for m in z.infolist():
            target = (dest / m.filename).resolve()
            if dest not in target.parents and target != dest:
                raise RuntimeError(f"Небезопасный путь в архиве: {m.filename}")
        z.extractall(dest)


async def _download(url: str, dest: Path, size: int | None, label: str, digest: str | None = None) -> None:
    import hashlib
    import time

    h = hashlib.sha256()
    done = 0
    last = 0.0
    async with httpx.AsyncClient(timeout=httpx.Timeout(60, read=300), follow_redirects=True,
                                 headers={"User-Agent": "NeoAI"}) as c:
        async with c.stream("GET", url) as r:
            r.raise_for_status()
            total = size or int(r.headers.get("content-length") or 0)
            with dest.open("wb") as f:
                async for chunk in r.aiter_bytes(1 << 20):
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    if time.monotonic() - last > 0.5:
                        last = time.monotonic()
                        bus.publish("runtime_progress", label=label, done=done, total=total)
    if digest and digest.startswith("sha256:") and h.hexdigest() != digest.split(":", 1)[1]:
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"Контрольная сумма {label} не совпадает — загрузка отклонена")
    bus.publish("runtime_progress", label=label, done=done, total=done)


def runtime_summary(st: dict) -> dict[str, Any]:
    return st
