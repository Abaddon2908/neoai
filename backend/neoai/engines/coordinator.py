"""Арбитр видеопамяти: не допускает одновременной загрузки тяжёлых моделей, которые не помещаются вместе."""
from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from ..events import bus
from ..hardware import hardware

ReleaseFn = Callable[[], Awaitable[None]]


class GpuCoordinator:
    def __init__(self) -> None:
        self._holders: dict[str, dict] = {}  # kind -> {"gpu": idx, "mb": int, "release": fn, "label": str}
        self._lock = asyncio.Lock()

    def register(self, kind: str, gpu: int | None, mb: int, release: ReleaseFn, label: str) -> None:
        self._holders[kind] = {"gpu": gpu, "mb": mb, "release": release, "label": label}

    def unregister(self, kind: str) -> None:
        self._holders.pop(kind, None)

    def holders(self) -> dict:
        return {k: {kk: vv for kk, vv in v.items() if kk != "release"} for k, v in self._holders.items()}

    async def acquire(self, kind: str, gpu: int | None, need_mb: int) -> list[str]:
        """Освобождает GPU от других тяжёлых моделей, если им не хватит места вместе.

        Возвращает список выгруженных компонентов.
        """
        if gpu is None:
            return []
        released: list[str] = []
        async with self._lock:
            for other, h in list(self._holders.items()):
                if other == kind or h["gpu"] != gpu:
                    continue
                free = _free_mb(gpu)
                if free is not None and free >= need_mb + 300:
                    break
                try:
                    await h["release"]()
                    released.append(h["label"])
                    bus.notify(f"Освобождена видеопамять: выгружена «{h['label']}»", "info")
                except Exception as e:  # noqa: BLE001
                    bus.notify(f"Не удалось выгрузить {h['label']}: {e}", "warning")
                self._holders.pop(other, None)
        return released


def _free_mb(gpu: int) -> int | None:
    for g in hardware.gpus():
        if g.index == gpu:
            return g.vram_free_mb
    return None


coordinator = GpuCoordinator()
