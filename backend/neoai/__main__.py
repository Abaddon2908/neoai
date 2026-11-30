"""Точка входа NeoAI Core: `python -m neoai --port 17860 --token ...`.

Запускает два сервера в одном процессе:
* внутренний API для интерфейса (всегда 127.0.0.1);
* локальный OpenAI-совместимый API (127.0.0.1 по умолчанию; 0.0.0.0 — только при явном включении и с ключами).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

import uvicorn

from .api.openai_compat import create_openai_app
from .app import build_context, create_app


def main() -> None:
    ap = argparse.ArgumentParser(prog="neoai-core")
    ap.add_argument("--port", type=int, default=int(os.environ.get("NEOAI_PORT", 17860)))
    ap.add_argument("--token", default=os.environ.get("NEOAI_TOKEN"))
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--static", default=os.environ.get("NEOAI_STATIC"), help="Папка собранного интерфейса (режим браузера)")
    ap.add_argument("--resources", default=os.environ.get("NEOAI_RESOURCES"))
    ap.add_argument("--parent-pid", type=int, default=None, help="Завершиться, если родительский процесс закрыт")
    args = ap.parse_args()

    if args.resources:
        os.environ["NEOAI_RESOURCES"] = args.resources
    ctx = build_context(Path(args.data_dir) if args.data_dir else None, args.token)
    app = create_app(ctx, Path(args.static) if args.static else None)
    print(f"NEOAI_READY port={args.port} token={ctx.token}", flush=True)

    async def serve() -> None:
        servers = [uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning"))]
        api_cfg = ctx.settings.get("api")
        if api_cfg.get("enabled"):
            host = "0.0.0.0" if api_cfg.get("external_access") and api_cfg.get("api_keys") else "127.0.0.1"
            api_port = int(api_cfg.get("port") or 17861)
            if _port_free(host, api_port):
                servers.append(uvicorn.Server(uvicorn.Config(create_openai_app(ctx), host=host, port=api_port,
                                                             log_level="warning")))
            else:
                # занятый порт не должен мешать работе основного приложения
                from .events import bus

                msg = f"Порт {api_port} занят другой программой — локальный API не запущен. Измените порт в настройках."
                print("WARNING:", msg, flush=True)
                bus.recent.append({"type": "notify", "level": "warning", "message": msg})
        tasks = [asyncio.create_task(s.serve()) for s in servers]
        if args.parent_pid:
            tasks.append(asyncio.create_task(_watch_parent(args.parent_pid, servers)))
        await asyncio.gather(*tasks, return_exceptions=True)

    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
    sys.exit(0)


def _port_free(host: str, port: int) -> bool:
    import socket

    with socket.socket() as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


async def _watch_parent(pid: int, servers) -> None:
    import psutil

    while True:
        await asyncio.sleep(2)
        if not psutil.pid_exists(pid):
            for s in servers:
                s.should_exit = True
            return


if __name__ == "__main__":
    main()
