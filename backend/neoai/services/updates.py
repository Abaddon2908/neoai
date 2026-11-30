"""Проверка обновлений приложения и компонентов, резервное копирование и восстановление."""
from __future__ import annotations

import json
import re
import sqlite3
import time
import zipfile
from pathlib import Path

import httpx

from ..config import APP_VERSION, Settings
from ..db import Database


def _vtuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4])


async def check_app_update(settings: Settings) -> dict:
    repo = (settings.get("updates.repo") or "").strip()
    if not repo:
        return {"status": "not_configured", "current": APP_VERSION,
                "message": "Источник обновлений не настроен (Настройки → Обновления → репозиторий GitHub)"}
    async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": "NeoAI"}) as c:
        r = await c.get(f"https://api.github.com/repos/{repo}/releases/latest")
        r.raise_for_status()
        rel = r.json()
    latest = rel.get("tag_name", "").lstrip("v")
    setup = next((a for a in rel.get("assets", []) if a["name"].lower().endswith(".exe")), None)
    return {"status": "update" if _vtuple(latest) > _vtuple(APP_VERSION) else "current", "current": APP_VERSION,
            "latest": latest, "notes": rel.get("body", "")[:4000], "url": rel.get("html_url"),
            "installer": setup["browser_download_url"] if setup else None,
            "installer_digest": setup.get("digest") if setup else None}


def create_backup(settings: Settings, db: Database, include_images: bool = False) -> Path:
    import secrets

    out = settings.backups_dir / f"NeoAI-backup-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.zip"
    snap = settings.backups_dir / "db-snapshot.sqlite"
    src = sqlite3.connect(db.path)
    dst = sqlite3.connect(snap)
    with dst:
        src.backup(dst)  # согласованная копия работающей БД
    src.close()
    dst.close()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps({"app": "NeoAI", "version": APP_VERSION, "created": time.time(),
                                                "include_images": include_images}))
        z.write(settings.path, "settings.json")
        z.write(snap, "neoai.db")
        if include_images:
            for p in settings.images_dir.rglob("*.png"):
                z.write(p, f"images/{p.relative_to(settings.images_dir).as_posix()}")
    snap.unlink(missing_ok=True)
    return out


def list_backups(settings: Settings) -> list[dict]:
    return [{"name": p.name, "path": str(p), "size": p.stat().st_size, "created": p.stat().st_mtime}
            for p in sorted(settings.backups_dir.glob("NeoAI-backup-*.zip"), reverse=True)]


def restore_backup(settings: Settings, db: Database, path: Path) -> dict:
    """Восстановление: текущее состояние предварительно сохраняется в отдельную копию."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        if "manifest.json" not in names or "neoai.db" not in names:
            raise ValueError("Это не резервная копия NeoAI")
        safety = create_backup(settings, db)
        tmp = settings.backups_dir / "restore.sqlite"
        tmp.write_bytes(z.read("neoai.db"))
        src = sqlite3.connect(tmp)
        with db._lock:  # noqa: SLF001
            src.backup(db.conn)
        src.close()
        tmp.unlink(missing_ok=True)
        if "settings.json" in names:
            settings.import_json(json.loads(z.read("settings.json")))
        if any(n.startswith("images/") for n in names):
            for n in names:
                if n.startswith("images/") and not n.endswith("/"):
                    target = (settings.images_dir / n[7:]).resolve()
                    if settings.images_dir.resolve() in target.parents:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(z.read(n))
    return {"restored": path.name, "previous_state_saved_to": safety.name}
