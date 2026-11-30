"""Хранилище: где лежат модели, движки и изображения; перенос на другой диск с обновлением путей."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path

from ..events import bus

KINDS = {
    "models": ("models_dir", "Модели"),
    "runtimes": ("runtimes_dir", "Движки (llama.cpp, ComfyUI)"),
    "images": ("images_dir", "Изображения"),
}


class StorageError(RuntimeError):
    pass


def dir_size(path: Path) -> int:
    total = 0
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir():
                            stack.append(Path(e.path))
                        else:
                            total += e.stat().st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _current(settings, kind: str) -> Path:
    return {"models": settings.models_dir, "runtimes": settings.runtimes_dir, "images": settings.images_dir}[kind]


def _disk(path: Path) -> dict:
    p = path
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        du = shutil.disk_usage(p)
        return {"free_mb": du.free // 2**20, "total_mb": du.total // 2**20, "drive": p.anchor or str(p)}
    except OSError:
        return {"free_mb": None, "total_mb": None, "drive": None}


def info(settings) -> list[dict]:
    out = []
    for kind, (key, label) in KINDS.items():
        p = _current(settings, kind)
        out.append({"kind": kind, "label": label, "path": str(p), "custom": bool(settings.get(key)),
                    "size_mb": dir_size(p) // 2**20, **_disk(p)})
    return out


def _same_or_inside(a: Path, b: Path) -> bool:
    a, b = a.resolve(), b.resolve()
    return a == b or b in a.parents


def _rewrite(value: str, src: str, dst: str) -> str:
    if value == src:
        return dst
    for sep in ("/", "\\"):
        if value.startswith(src + sep):
            return dst + value[len(src):]
    return value


class StorageMover:
    def __init__(self, ctx):
        self.ctx = ctx
        self.busy: dict | None = None

    async def move(self, kind: str, target: str) -> dict:
        if kind not in KINDS:
            raise StorageError("Неизвестный тип папки")
        if self.busy:
            raise StorageError("Перенос уже выполняется")
        ctx = self.ctx
        key = KINDS[kind][0]
        src = _current(ctx.settings, kind).resolve()
        dst = Path(target).expanduser()
        if not dst.is_absolute():
            raise StorageError("Укажите полный путь к папке")
        dst = dst.resolve()
        if dst == src:
            return {"moved": False, "path": str(dst)}
        if _same_or_inside(dst, src) or _same_or_inside(src, dst):
            raise StorageError("Новая папка не может находиться внутри текущей (и наоборот)")
        if kind == "models" and any(j["state"] not in ("done", "cancelled", "error") for j in ctx.models.jobs.values()):
            raise StorageError("Дождитесь окончания загрузок моделей или отмените их, затем повторите перенос")
        if kind == "runtimes" and ctx.runtimes.busy:
            raise StorageError("Дождитесь окончания установки движков, затем повторите перенос")
        dst.mkdir(parents=True, exist_ok=True)
        size = await asyncio.to_thread(dir_size, src)
        disk = _disk(dst)
        if disk["free_mb"] is not None and disk["free_mb"] * 2**20 < size * 1.05 + 200 * 2**20:
            raise StorageError(f"На целевом диске недостаточно места: нужно {size // 2**20} МБ, свободно {disk['free_mb']} МБ")
        self.busy = {"kind": kind, "done": 0, "total": size}
        try:
            # освобождаем файлы: движки и модели не должны быть открыты во время переноса
            if kind in ("models", "runtimes"):
                await ctx.llm.shutdown()
                await ctx.images.comfy.stop()
            bus.publish("storage_progress", kind=kind, done=0, total=size)
            await asyncio.to_thread(self._move_tree, src, dst, kind, size)
            await asyncio.to_thread(self._update_paths, kind, str(src), str(dst))
            ctx.settings.update({key: str(dst)})
            try:
                if src.exists() and not any(src.iterdir()):
                    src.rmdir()
            except OSError:
                pass
            bus.notify(f"{KINDS[kind][1]}: перенесено в {dst}", "success")
            bus.publish("storage_changed")
            return {"moved": True, "path": str(dst), "size_mb": size // 2**20}
        finally:
            self.busy = None

    def _move_tree(self, src: Path, dst: Path, kind: str, total: int) -> None:
        done = 0
        if not src.exists():
            return
        for item in list(src.iterdir()):
            target = dst / item.name
            if target.exists():
                if item.is_dir() and target.is_dir():
                    self._merge(item, target)
                    shutil.rmtree(item, ignore_errors=True)
                    continue
                raise StorageError(f"В новой папке уже есть {item.name} — выберите пустую папку")
            item_size = dir_size(item) if item.is_dir() else item.stat().st_size
            shutil.move(str(item), str(target))  # на другом диске — копирование с удалением исходника
            done += item_size
            if self.busy is not None:
                self.busy["done"] = done
            bus.publish("storage_progress", kind=kind, done=done, total=total, item=item.name)

    def _merge(self, src: Path, dst: Path) -> None:
        for item in src.iterdir():
            t = dst / item.name
            if item.is_dir() and t.is_dir():
                self._merge(item, t)
            elif not t.exists():
                shutil.move(str(item), str(t))

    def _update_paths(self, kind: str, src: str, dst: str) -> None:
        db = self.ctx.db
        if kind == "models":
            for r in db.query("SELECT id, files, meta FROM installed_models"):
                files = [_rewrite(f, src, dst) for f in json.loads(r["files"])]
                meta = json.loads(r["meta"] or "{}")
                for k in ("mmproj", "dir"):
                    if isinstance(meta.get(k), str):
                        meta[k] = _rewrite(meta[k], src, dst)
                db.execute("UPDATE installed_models SET files=?, meta=? WHERE id=?",
                           (json.dumps(files), json.dumps(meta, ensure_ascii=False), r["id"]))
            # незавершённые (отменённые/ошибочные) загрузки ссылаются на старые пути — убираем
            self.ctx.models.jobs = {k: j for k, j in self.ctx.models.jobs.items() if j["state"] == "done"}
            self.ctx.models._persist()  # noqa: SLF001
        elif kind == "images":
            for r in db.query("SELECT id, path FROM gallery"):
                db.execute("UPDATE gallery SET path=? WHERE id=?", (_rewrite(r["path"], src, dst), r["id"]))
