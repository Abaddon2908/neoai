"""Настройки NeoAI: хранятся локально в JSON, с резервными копиями и импортом/экспортом."""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any

APP_NAME = "NeoAI"
APP_VERSION = "0.1.5"


def default_data_dir() -> Path:
    env = os.environ.get("NEOAI_DATA_DIR")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME


DEFAULTS: dict[str, Any] = {
    "language": "ru",
    "theme": "dark",  # dark | light | system
    "accent": "#e5484d",
    "font_scale": 1.0,
    "performance_profile": "auto",  # auto | eco | performance | custom
    "custom_profile": {
        "device": "auto",  # auto | cpu | gpu:N | hybrid
        "vram_limit_mb": None,
        "cpu_threads": None,
        "gpu_layers": None,  # None = авто, -1 = все слои
        "context_size": 8192,
        "batch_size": 512,
        "kv_cache_type": "f16",  # f16 | q8_0 | q4_0
        "use_mmap": True,
        "mlock": False,
        "flash_attention": "auto",
    },
    "devices": {"llm": "auto", "image": "auto", "stt": "auto", "embedding": "cpu"},
    "default_model": "auto",
    "models_dir": None,  # None = <data>/models
    "images_dir": None,  # None = <data>/images
    "runtimes_dir": None,  # None = <data>/runtimes (llama.cpp, ComfyUI)
    "memory": {"enabled": True, "auto_suggest": True, "max_in_prompt": 12},
    "history": {"save": True, "retention_days": 0},
    "internet": {"enabled": False, "searx_url": "", "provider": "auto", "tor_enabled": False, "tor_port": 9150,
                 "max_results": 6, "fetch_pages": 3},
    "notifications": {"enabled": True, "sound": False},
    "autostart": False,
    "minimize_to_tray": True,
    "voice": {
        "input_device": "",
        "output_device": "",
        "stt_model": "",
        "tts_voice": "",
        "tts_speed": 1.0,
        "tts_volume": 1.0,
        "auto_speak": False,
        "hotkey_record": "Ctrl+Shift+Space",
        "language": "ru",
    },
    "images": {
        "adult_content": False,  # художественный контент 18+ — только после подтверждения возраста
        "age_confirmed": False,
        "default_model": "",
        "comfy_port": 8189,
    },
    "api": {
        "enabled": True,
        "external_access": False,
        "host": "127.0.0.1",
        "port": 17861,
        "api_keys": [],
        "allowed_origins": [],
    },
    "code": {"trusted_folders": [], "command_timeout_s": 600},
    "updates": {"check_on_start": True, "channel": "stable", "repo": "", "auto_update_components": False},
    "hf_token": "",
    "hf_endpoint": "https://huggingface.co",  # можно указать зеркало
    "runtime": {"llama_variant": "auto", "llama_version": None, "comfy_version": None},
    "onboarding_done": False,
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class Settings:
    """Потокобезопасное хранилище настроек."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "settings.json"
        self._lock = threading.RLock()
        self._data = copy.deepcopy(DEFAULTS)
        if self.path.exists():
            try:
                self._data = _deep_merge(DEFAULTS, json.loads(self.path.read_text("utf-8")))
            except (OSError, json.JSONDecodeError):
                # повреждённый файл — сохраняем копию и стартуем с умолчаний
                shutil.copy2(self.path, self.path.with_suffix(f".broken-{int(time.time())}.json"))
        self.save()

    # --- доступ -----------------------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        with self._lock:
            cur: Any = self._data
            for part in dotted.split("."):
                if not isinstance(cur, dict) or part not in cur:
                    return default
                cur = cur[part]
            return copy.deepcopy(cur)

    def all(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, patch: dict) -> dict:
        with self._lock:
            self._data = _deep_merge(self._data, patch)
            self.save()
            return self.all()

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), "utf-8")
            os.replace(tmp, self.path)

    def reset(self) -> dict:
        with self._lock:
            self._data = copy.deepcopy(DEFAULTS)
            self.save()
            return self.all()

    # --- пути ---------------------------------------------------------------
    @property
    def models_dir(self) -> Path:
        p = Path(self.get("models_dir") or self.data_dir / "models")
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def images_dir(self) -> Path:
        p = Path(self.get("images_dir") or self.data_dir / "images")
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def runtimes_dir(self) -> Path:
        p = Path(self.get("runtimes_dir") or self.data_dir / "runtimes")
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def uploads_dir(self) -> Path:
        p = self.data_dir / "uploads"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def backups_dir(self) -> Path:
        p = self.data_dir / "backups"
        p.mkdir(parents=True, exist_ok=True)
        return p

    # --- импорт/экспорт -----------------------------------------------------
    def export_json(self, include_secrets: bool = False) -> dict:
        data = self.all()
        if not include_secrets:
            data["hf_token"] = ""
            data["api"]["api_keys"] = []
        return {"app": APP_NAME, "version": APP_VERSION, "settings": data}

    def import_json(self, payload: dict) -> dict:
        settings = payload.get("settings", payload)
        if not isinstance(settings, dict):
            raise ValueError("Неверный формат файла настроек")
        allowed = {k: v for k, v in settings.items() if k in DEFAULTS}
        return self.update(allowed)
