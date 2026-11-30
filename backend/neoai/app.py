"""NeoAI Core: внутренний API для интерфейса (127.0.0.1, защищён токеном сессии)."""
from __future__ import annotations

import asyncio
import base64
import hmac
import json
import mimetypes
import os
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import catalog as catalog_mod
from . import router as router_mod
from .config import APP_VERSION, Settings, default_data_dir
from .db import Database
from .engines.llm import EngineError, LLMEngine, ollama_models
from .events import bus
from .gguf_meta import summarize
from .hardware import hardware
from .models_manager import DownloadError, ModelManager
from .optimizer import HwView, optimize_llm, recommend_tier
from .runtimes import RuntimeManager
from .services import updates as upd
from .services.chat import ChatService, sse
from .services.files import DocumentStore, kind_of
from .services.images import ImageError, ImageService
from .services.memory import CATEGORIES, MemoryStore
from .services.voice import VoiceError, VoiceService
from .services.storage import StorageError, StorageMover
from .services.storage import info as storage_info
from .services.web import WebError, WebSearch
from .services.workspace import PendingActions, Workspace, WorkspaceError, detect_project

TAURI_ORIGINS = ["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost",
                 "http://localhost:1420", "http://127.0.0.1:1420"]


@dataclass
class Context:
    settings: Settings
    db: Database
    models: ModelManager
    runtimes: RuntimeManager
    llm: LLMEngine
    docs: DocumentStore
    memory: MemoryStore
    web: WebSearch
    images: ImageService
    voice: VoiceService
    actions: PendingActions
    chat: ChatService
    token: str


def build_context(data_dir: Path | None = None, token: str | None = None) -> Context:
    settings = Settings(data_dir or default_data_dir())
    db = Database(settings.data_dir / "neoai.db")
    models = ModelManager(settings, db)
    runtimes = RuntimeManager(settings, db)
    llm = LLMEngine(runtimes, models, settings)
    docs = DocumentStore(db, settings.uploads_dir)
    memory = MemoryStore(db)
    web = WebSearch(settings)
    images = ImageService(settings, db, models, runtimes)
    voice = VoiceService(settings, models)
    actions = PendingActions()
    chat = ChatService(settings, db, llm, models, docs, memory, web, images, actions)
    return Context(settings, db, models, runtimes, llm, docs, memory, web, images, voice, actions, chat,
                   token or os.environ.get("NEOAI_TOKEN") or secrets.token_urlsafe(24))


def create_app(ctx: Context, static_dir: Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        bus.bind_loop(asyncio.get_running_loop())
        _apply_history_policy(ctx)
        yield
        await ctx.llm.shutdown()
        await ctx.images.comfy.stop()

    app = FastAPI(title="NeoAI Core", version=APP_VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=TAURI_ORIGINS, allow_credentials=False,
                       allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def auth(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and path != "/api/health" and request.method != "OPTIONS":
            tok = request.headers.get("x-neoai-token") or request.query_params.get("token") or ""
            if not hmac.compare_digest(tok, ctx.token):
                return JSONResponse({"detail": "Неверный токен сессии"}, 401)
        return await call_next(request)

    @app.exception_handler(EngineError)
    @app.exception_handler(ImageError)
    @app.exception_handler(VoiceError)
    @app.exception_handler(WorkspaceError)
    @app.exception_handler(WebError)
    @app.exception_handler(DownloadError)
    @app.exception_handler(StorageError)
    async def known_errors(request: Request, exc: Exception):
        return JSONResponse({"detail": str(exc)}, 400)

    s, db = ctx.settings, ctx.db

    # ================================================================ общее
    @app.get("/api/health")
    async def health():
        return {"ok": True, "version": APP_VERSION}

    @app.get("/api/bootstrap")
    async def bootstrap():
        return {"version": APP_VERSION, "settings": s.all(), "hardware": hardware.static_info(),
                "nvml": hardware.nvml_available, "runtimes": ctx.runtimes.status(),
                "onboarding_done": s.get("onboarding_done"), "data_dir": str(s.data_dir),
                "memory_categories": CATEGORIES, "catalog_categories": catalog_mod.CATEGORIES,
                "task_labels": router_mod.TASK_LABELS, "notifications": bus.recent[-10:]}

    @app.get("/api/events")
    async def events(request: Request):
        q = bus.subscribe()

        async def gen():
            try:
                yield sse({"type": "hello", "ts": time.time()})
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(q.get(), 15)
                        yield sse(ev)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
            finally:
                bus.unsubscribe(q)

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    # ============================================================== настройки
    @app.get("/api/settings")
    async def get_settings():
        return s.all()

    @app.patch("/api/settings")
    async def patch_settings(patch: dict = Body(...)):
        if "images" in patch and patch["images"].get("adult_content") and not (
                patch["images"].get("age_confirmed") or s.get("images.age_confirmed")):
            raise HTTPException(400, "Сначала подтвердите, что вам исполнилось 18 лет")
        if "api" in patch:
            api = {**s.get("api"), **patch["api"]}
            if api.get("external_access") and not [k for k in api.get("api_keys") or [] if len(k) >= 16]:
                raise HTTPException(400, "Для внешнего доступа к API создайте ключ (не короче 16 символов)")
        if "models_dir" in patch and patch["models_dir"]:
            Path(patch["models_dir"]).mkdir(parents=True, exist_ok=True)
        if "images_dir" in patch and patch["images_dir"]:
            Path(patch["images_dir"]).mkdir(parents=True, exist_ok=True)
        res = s.update(patch)
        bus.publish("settings_changed")
        return res

    @app.post("/api/settings/reset")
    async def reset_settings():
        return s.reset()

    @app.get("/api/settings/export")
    async def export_settings(secrets_: bool = Query(False, alias="secrets")):
        return s.export_json(secrets_)

    @app.post("/api/settings/import")
    async def import_settings(payload: dict = Body(...)):
        return s.import_json(payload)

    @app.post("/api/api-keys")
    async def new_api_key():
        key = "neo-" + secrets.token_urlsafe(32)
        s.update({"api": {"api_keys": [*(s.get("api.api_keys") or []), key]}})
        return {"key": key}

    # =============================================================== оборудование
    @app.get("/api/hardware")
    async def hw():
        return await asyncio.to_thread(hardware.snapshot, s.models_dir)

    @app.get("/api/monitor")
    async def monitor():
        snap = await asyncio.to_thread(hardware.snapshot, s.models_dir)
        from .engines.coordinator import coordinator

        return {"hardware": snap, "llm": ctx.llm.status(), "image_job": ctx.images.current_job,
                "comfy_running": ctx.images.comfy.running(), "gpu_holders": coordinator.holders()}

    @app.get("/api/hardware/recommendation")
    async def recommendation():
        snap = hardware.snapshot(s.models_dir)
        rec = recommend_tier(HwView.from_snapshot(snap))
        return {**rec, "bundle": catalog_mod.BUNDLES[rec["tier"]]}

    # ===================================================================== чаты
    @app.get("/api/chats")
    async def chats(q: str | None = None, mode: str | None = None):
        return db.list_chats(q, mode)

    @app.post("/api/chats")
    async def create_chat(body: dict = Body(default={})):
        ws = body.get("workspace")
        if ws:
            Workspace(ws)  # проверка пути
        return db.create_chat(body.get("title") or "Новый чат", body.get("mode") or "chat", ws)

    @app.patch("/api/chats/{chat_id}")
    async def update_chat(chat_id: str, body: dict = Body(...)):
        return db.update_chat(chat_id, **body)

    @app.delete("/api/chats/{chat_id}")
    async def delete_chat(chat_id: str):
        db.delete_chat(chat_id)
        return {"ok": True}

    @app.delete("/api/chats")
    async def delete_all():
        db.delete_all_chats()
        return {"ok": True}

    @app.get("/api/chats/{chat_id}/messages")
    async def messages(chat_id: str):
        return db.list_messages(chat_id)

    @app.post("/api/chats/{chat_id}/send")
    async def send(chat_id: str, body: dict = Body(...)):
        gen = ctx.chat.run(chat_id, body.get("text", ""), model=body.get("model"), attachments=body.get("attachments"),
                           web=bool(body.get("web")), deep=bool(body.get("deep")), regenerate=bool(body.get("regenerate")),
                           edit_message_id=body.get("edit_message_id"))
        return StreamingResponse(gen, media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/api/chats/{chat_id}/stop")
    async def stop(chat_id: str):
        ctx.chat.cancel_flags[chat_id] = True
        return {"ok": True}

    @app.get("/api/chats/{chat_id}/export")
    async def export_chat(chat_id: str):
        chat = db.get_chat(chat_id)
        if not chat:
            raise HTTPException(404)
        lines = [f"# {chat['title']}\n"]
        for m in db.list_messages(chat_id):
            who = {"user": "Вы", "assistant": "NeoAI"}.get(m["role"], m["role"])
            lines.append(f"## {who}\n\n{m['content']}\n")
        return PlainTextResponse("\n".join(lines), media_type="text/markdown; charset=utf-8")

    @app.post("/api/messages/{mid}/remember")
    async def remember_message(mid: str, body: dict = Body(default={})):
        m = db.get_message(mid)
        if not m:
            raise HTTPException(404)
        return ctx.memory.add(body.get("content") or m["content"][:1000], body.get("category", "fact"), source_chat=m["chat_id"])

    # ======================================================= загрузки и документы
    @app.post("/api/uploads")
    async def upload(file: UploadFile = File(...), index: bool = Form(True)):
        data = await file.read()
        name = file.filename or "file"
        path = await asyncio.to_thread(ctx.docs.save_upload, name, data)
        k = kind_of(name)
        if k == "image":
            return {"type": "image", "name": name, "path": str(path), "size": len(data), "mime": file.content_type}
        try:
            doc = await asyncio.to_thread(ctx.docs.ingest, path, name)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Не удалось прочитать файл: {e}") from e
        if ctx.models.installed("embedding") and doc["chunks"] > 4:
            asyncio.create_task(_embed_doc(doc["id"]))
        return {"type": "document", "name": name, "doc_id": doc["id"], "chars": doc["chars"], "chunks": doc["chunks"],
                "kind": doc["kind"], "size": len(data)}

    async def _embed_doc(doc_id: str) -> None:
        try:
            await ctx.docs.embed_document(doc_id, ctx.llm.embed)
            bus.publish("document_embedded", doc_id=doc_id)
        except Exception as e:  # noqa: BLE001
            bus.notify(f"Не удалось построить векторный индекс: {e}", "warning")

    @app.get("/api/uploads/file")
    async def upload_file(path: str):
        p = Path(path).resolve()
        if s.uploads_dir.resolve() not in p.parents or not p.exists():
            raise HTTPException(404)
        return FileResponse(p)

    @app.get("/api/documents")
    async def documents():
        return ctx.docs.list()

    @app.get("/api/documents/{doc_id}/preview")
    async def doc_preview(doc_id: str, chars: int = 6000):
        d = ctx.docs.get(doc_id)
        if not d:
            raise HTTPException(404)
        return {**d, "preview": ctx.docs.full_text(doc_id)[:chars]}

    @app.delete("/api/documents/{doc_id}")
    async def delete_doc(doc_id: str):
        ctx.docs.delete(doc_id)
        return {"ok": True}

    @app.post("/api/documents/search")
    async def doc_search(body: dict = Body(...)):
        embed = ctx.llm.embed if ctx.models.installed("embedding") else None
        return await ctx.docs.search(body["query"], body.get("doc_ids"), int(body.get("k", 10)), embed)

    @app.post("/api/documents/{doc_id}/embed")
    async def doc_embed(doc_id: str):
        ok = await ctx.docs.embed_document(doc_id, ctx.llm.embed)
        if not ok:
            raise HTTPException(400, "Модель эмбеддингов не установлена")
        return {"ok": True}

    # =================================================================== модели
    @app.get("/api/models/installed")
    async def installed():
        return ctx.models.installed() + await ollama_models()

    @app.get("/api/models/catalog")
    async def catalog_view():
        snap = await asyncio.to_thread(hardware.snapshot)
        return {"categories": catalog_mod.CATEGORIES, "items": ctx.models.catalog_view(snap)}

    @app.get("/api/models/plan/{entry_id}")
    async def plan(entry_id: str):
        return await ctx.models.plan(entry_id)

    @app.post("/api/models/download")
    async def download(body: dict = Body(...)):
        return await ctx.models.start_download(body["entry_id"], bool(body.get("confirmed")))

    @app.get("/api/downloads")
    async def downloads():
        return ctx.models.list_jobs()

    @app.post("/api/downloads/{job_id}/{action}")
    async def download_action(job_id: str, action: str):
        if job_id not in ctx.models.jobs:
            raise HTTPException(404)
        if action == "pause":
            return ctx.models.pause(job_id)
        if action == "resume":
            return ctx.models.resume(job_id)
        if action == "cancel":
            ctx.models.cancel(job_id)
            return {"ok": True}
        raise HTTPException(400, "Неизвестное действие")

    @app.delete("/api/models/{model_id}")
    async def delete_model(model_id: str):
        if ctx.llm.current and ctx.llm.current["model_id"] == model_id:
            await ctx.llm.unload()
        ctx.models.delete(model_id)
        return {"ok": True}

    @app.post("/api/models/import")
    async def import_model(body: dict = Body(...)):
        try:
            m = await asyncio.to_thread(ctx.models.import_local, body["path"], body.get("kind"), bool(body.get("copy")),
                                        body.get("name"))
        except (FileNotFoundError, ValueError) as e:
            raise HTTPException(400, str(e)) from e
        if body.get("mmproj"):
            meta = {**m["meta"], "mmproj": body["mmproj"]}
            m = ctx.models.register(m["name"], "vision", m["files"], meta=meta, model_id=m["id"])
        return m

    @app.get("/api/models/updates")
    async def model_updates():
        return await ctx.models.check_updates()

    @app.get("/api/models/{model_id}/plan")
    async def model_plan(model_id: str, ctx_size: int | None = None):
        m = ctx.models.get_installed(model_id)
        if not m or m["kind"] not in ("llm", "vision", "embedding"):
            raise HTTPException(404)
        meta = await asyncio.to_thread(summarize, Path(m["files"][0]))
        hwv = HwView.from_snapshot(hardware.snapshot())
        p = optimize_llm(meta, hwv, s.get("performance_profile"), s.get("custom_profile"), s.get("devices.llm"), ctx_size)
        return {"meta": meta, "params": p.to_dict()}

    @app.post("/api/llm/load")
    async def llm_load(body: dict = Body(...)):
        cur = await ctx.llm.ensure_loaded(body["model_id"], body.get("ctx_size"))
        return ctx.llm.status() if cur else {}

    @app.post("/api/llm/unload")
    async def llm_unload():
        await ctx.llm.unload()
        return ctx.llm.status()

    @app.get("/api/llm/status")
    async def llm_status():
        return ctx.llm.status()

    @app.get("/api/llm/logs")
    async def llm_logs():
        return PlainTextResponse(ctx.llm.logs())

    # ================================================================ хранилище
    mover = StorageMover(ctx)

    @app.get("/api/storage")
    async def storage():
        return {"folders": await asyncio.to_thread(storage_info, s), "busy": mover.busy}

    @app.post("/api/storage/move")
    async def storage_move(body: dict = Body(...)):
        """Перенос одной или нескольких папок. Проверки выполняются сразу, сам перенос — в фоне."""
        kinds = body.get("kinds") or [body["kind"]]
        targets = body.get("targets") or {body["kind"]: body["target"]}
        if mover.busy:
            raise HTTPException(400, "Перенос уже выполняется")

        async def job():
            for k in kinds:
                try:
                    await mover.move(k, targets[k])
                except Exception as e:  # noqa: BLE001
                    bus.notify(f"Перенос не выполнен: {e}", "error")
                    bus.publish("storage_changed", error=str(e))
                    return

        asyncio.create_task(job())
        return {"started": True}

    # ================================================================== движки
    @app.get("/api/runtimes")
    async def runtimes():
        return ctx.runtimes.status()

    def _gpu() -> dict | None:
        snap = hardware.snapshot()
        return max(snap["gpus"], key=lambda g: g.get("vram_total_mb") or 0) if snap["gpus"] else None

    @app.get("/api/runtimes/llama/check")
    async def llama_check():
        return await ctx.runtimes.check_llama_update(_gpu(), hardware.cuda_driver_version)

    runtime_tasks: dict[str, asyncio.Task] = {}

    @app.post("/api/runtimes/{component}/install")
    async def install_runtime(component: str):
        async def job():
            try:
                if component == "llama":
                    await ctx.llm.unload()
                    await ctx.runtimes.install_llama(_gpu(), hardware.cuda_driver_version)
                elif component == "comfy":
                    await ctx.images.comfy.stop()
                    await ctx.runtimes.install_comfy(hardware.cuda_driver_version)
                bus.publish("runtimes_changed")
            except Exception as e:  # noqa: BLE001
                bus.notify(f"Ошибка установки {component}: {e}", "error")
                bus.publish("runtimes_changed", error=str(e))

        if component not in ("llama", "comfy"):
            raise HTTPException(404)
        runtime_tasks[component] = asyncio.create_task(job())
        return {"started": True}

    @app.post("/api/runtimes/{component}/cancel")
    async def cancel_runtime(component: str):
        return {"cancelled": await _cancel_runtime(component)}

    async def _cancel_runtime(component: str) -> bool:
        t = runtime_tasks.pop(component, None)
        if t and not t.done():
            t.cancel()
            try:
                await t
            except BaseException:  # noqa: BLE001
                pass
            ctx.runtimes.busy.pop(component, None)
            bus.publish("runtimes_changed")
            return True
        return False

    @app.post("/api/runtimes/{component}/install-local")
    async def install_runtime_local(component: str, body: dict = Body(...)):
        """Установка движка из архивов, скачанных пользователем в браузере."""
        paths = body.get("paths") or []
        if not paths:
            raise HTTPException(400, "Выберите файлы архивов")
        await _cancel_runtime(component)  # прерываем загрузку из интернета, если она идёт
        if component == "llama":
            await ctx.llm.unload()
            fn = ctx.runtimes.install_llama_local(paths)
        elif component == "comfy":
            await ctx.images.comfy.stop()
            fn = ctx.runtimes.install_comfy_local(paths[0])
        else:
            raise HTTPException(404)

        async def job():
            try:
                await fn
                bus.publish("runtimes_changed")
            except Exception as e:  # noqa: BLE001
                bus.notify(f"Ошибка установки из файла: {e}", "error")
                bus.publish("runtimes_changed", error=str(e))

        runtime_tasks[component] = asyncio.create_task(job())
        return {"started": True}

    @app.post("/api/runtimes/{component}/rollback")
    async def rollback(component: str):
        await ctx.llm.unload()
        await ctx.images.comfy.stop()
        try:
            return ctx.runtimes.rollback(component)
        except RuntimeError as e:
            raise HTTPException(400, str(e)) from e

    # ============================================================ изображения
    @app.get("/api/images/options")
    async def image_options():
        return {**ctx.images.available_models(), "comfy_installed": ctx.runtimes.comfy_dir() is not None,
                "adult_enabled": bool(s.get("images.adult_content") and s.get("images.age_confirmed"))}

    @app.post("/api/images/generate")
    async def image_generate(body: dict = Body(...)):
        queue: asyncio.Queue = asyncio.Queue()

        async def on_progress(p: dict) -> None:
            await queue.put({"type": "progress", **p})

        async def gen():
            task = asyncio.create_task(ctx.images.generate(body, on_progress))
            try:
                while not task.done() or not queue.empty():
                    try:
                        yield sse(await asyncio.wait_for(queue.get(), 0.3))
                    except asyncio.TimeoutError:
                        continue
                yield sse({"type": "done", **task.result()})
            except Exception as e:  # noqa: BLE001
                yield sse({"type": "error", "message": str(e)})
            finally:
                if not task.done():
                    await ctx.images.comfy.interrupt()

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.post("/api/images/interrupt")
    async def image_interrupt():
        await ctx.images.comfy.interrupt()
        return {"ok": True}

    @app.get("/api/images/gallery")
    async def gallery(limit: int = 200, offset: int = 0):
        return ctx.images.gallery(limit, offset)

    @app.get("/api/images/file/{gid}")
    async def image_file(gid: str):
        r = db.one("SELECT path FROM gallery WHERE id=?", (gid,))
        if not r or not Path(r["path"]).exists():
            raise HTTPException(404)
        return FileResponse(r["path"], media_type="image/png")

    @app.delete("/api/images/{gid}")
    async def image_delete(gid: str):
        ctx.images.delete_image(gid)
        return {"ok": True}

    @app.post("/api/images/remove-bg")
    async def remove_bg(body: dict = Body(...)):
        data = base64.b64decode(body["image_b64"])
        out = await asyncio.to_thread(ctx.images.remove_background, data)
        return ctx.images.save_to_gallery(out, "Удаление фона", {"mode": "remove_bg"})

    @app.post("/api/images/replace-bg")
    async def replace_bg(body: dict = Body(...)):
        data = base64.b64decode(body["image_b64"])
        bg = base64.b64decode(body["background_b64"]) if body.get("background_b64") else None
        if body.get("background_prompt") and not bg:
            res = await ctx.images.generate({"prompt": body["background_prompt"], "preset": "photo"})
            bg = Path(res["images"][0]["path"]).read_bytes()
        out = await asyncio.to_thread(ctx.images.replace_background, data, bg, body.get("color", "#ffffff"))
        return ctx.images.save_to_gallery(out, body.get("background_prompt") or "Замена фона", {"mode": "replace_bg"})

    # ========================================================== программирование
    def _ws(chat_id: str) -> Workspace:
        chat = db.get_chat(chat_id)
        if not chat or not chat.get("workspace"):
            raise HTTPException(400, "Для этого чата не открыта папка проекта")
        return Workspace(chat["workspace"], chat["workspace"] in (s.get("code.trusted_folders") or []))

    @app.post("/api/code/open")
    async def code_open(body: dict = Body(...)):
        ws = Workspace(body["path"])
        if body.get("trusted"):
            trusted = set(s.get("code.trusted_folders") or [])
            trusted.add(str(ws.root))
            s.update({"code": {"trusted_folders": sorted(trusted)}})
        chat = db.create_chat(f"Проект: {ws.root.name}", "code", str(ws.root))
        return {"chat": chat, "project": detect_project(ws.root)}

    @app.get("/api/code/project")
    async def code_project(chat_id: str):
        ws = _ws(chat_id)
        return {"root": str(ws.root), "trusted": ws.trusted, **detect_project(ws.root)}

    @app.get("/api/code/tree")
    async def code_tree(chat_id: str, path: str = "."):
        return _ws(chat_id).tree(path, max_depth=6, max_entries=3000)

    @app.get("/api/code/file")
    async def code_file(chat_id: str, path: str):
        ws = _ws(chat_id)
        p = ws.resolve(path)
        if not p.is_file() or p.stat().st_size > 2_000_000:
            raise HTTPException(400, "Файл не найден или слишком большой")
        return PlainTextResponse(p.read_text("utf-8", errors="replace"))

    @app.post("/api/code/run")
    async def code_run(body: dict = Body(...)):
        """Команда, запущенная пользователем вручную из интерфейса (нажатие кнопки = подтверждение)."""
        ws = _ws(body["chat_id"])

        async def gen():
            q: asyncio.Queue = asyncio.Queue()

            async def on_out(line: str) -> None:
                await q.put(line)

            task = asyncio.create_task(ws.run(body["command"], int(s.get("code.command_timeout_s") or 600), on_out))
            while not task.done() or not q.empty():
                try:
                    yield sse({"type": "terminal", "text": await asyncio.wait_for(q.get(), 0.25)})
                except asyncio.TimeoutError:
                    continue
            r = task.result()
            yield sse({"type": "terminal_done", "exit_code": r["exit_code"], "duration_s": r["duration_s"]})

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.post("/api/code/trust")
    async def code_trust(body: dict = Body(...)):
        trusted = set(s.get("code.trusted_folders") or [])
        (trusted.add if body.get("trusted") else trusted.discard)(str(Path(body["path"]).resolve()))
        s.update({"code": {"trusted_folders": sorted(trusted)}})
        return {"trusted_folders": sorted(trusted)}

    @app.get("/api/actions")
    async def actions():
        return ctx.actions.list()

    @app.post("/api/actions/{aid}")
    async def action_decide(aid: str, body: dict = Body(...)):
        if not ctx.actions.resolve(aid, bool(body.get("approved")), bool(body.get("remember"))):
            raise HTTPException(404, "Действие не найдено или уже обработано")
        return {"ok": True}

    # =================================================================== память
    @app.get("/api/memory")
    async def memory_list(q: str | None = None, status: str | None = None, category: str | None = None):
        return ctx.memory.list(q, status, category)

    @app.post("/api/memory")
    async def memory_add(body: dict = Body(...)):
        return ctx.memory.add(body["content"], body.get("category", "fact"))

    @app.patch("/api/memory/{mid}")
    async def memory_update(mid: str, body: dict = Body(...)):
        r = ctx.memory.update(mid, body.get("content"), body.get("category"), body.get("status"))
        if not r:
            raise HTTPException(404)
        return r

    @app.delete("/api/memory/{mid}")
    async def memory_delete(mid: str):
        ctx.memory.delete(mid)
        return {"ok": True}

    @app.delete("/api/memory")
    async def memory_clear():
        ctx.memory.clear()
        return {"ok": True}

    # ================================================================ интернет
    @app.post("/api/web/search")
    async def web_search(body: dict = Body(...)):
        if not s.get("internet.enabled"):
            raise HTTPException(400, "Доступ в интернет отключён в настройках")
        return await ctx.web.search(body["q"], int(body.get("limit", 8)))

    # ==================================================================== голос
    @app.get("/api/voice/status")
    async def voice_status():
        return {"stt": ctx.voice.stt_available(), "voices": ctx.voice.voices()}

    @app.post("/api/voice/transcribe")
    async def voice_transcribe(file: UploadFile = File(...), language: str | None = Form(None)):
        return await ctx.voice.transcribe(await file.read(), language)

    @app.post("/api/voice/speak")
    async def voice_speak(body: dict = Body(...)):
        wav = await ctx.voice.synthesize(body.get("text", ""), body.get("voice"), body.get("speed"))
        return Response(wav, media_type="audio/wav")

    # ========================================================== обновления/копии
    @app.get("/api/updates/check")
    async def updates_check():
        out: dict[str, Any] = {}
        try:
            out["app"] = await upd.check_app_update(s)
        except Exception as e:  # noqa: BLE001
            out["app"] = {"status": "error", "error": str(e)}
        try:
            out["llama"] = await ctx.runtimes.check_llama_update(_gpu(), hardware.cuda_driver_version)
        except Exception as e:  # noqa: BLE001
            out["llama"] = {"status": "error", "error": str(e)}
        return out

    @app.get("/api/backups")
    async def backups():
        return upd.list_backups(s)

    @app.post("/api/backups")
    async def backup_create(body: dict = Body(default={})):
        p = await asyncio.to_thread(upd.create_backup, s, db, bool(body.get("include_images")))
        return {"name": p.name, "path": str(p)}

    @app.post("/api/backups/restore")
    async def backup_restore(body: dict = Body(...)):
        p = (s.backups_dir / Path(body["name"]).name)
        if not p.exists():
            raise HTTPException(404)
        return await asyncio.to_thread(upd.restore_backup, s, db, p)

    # ============================================================ первый запуск
    @app.get("/api/onboarding/plan")
    async def onboarding_plan():
        snap = await asyncio.to_thread(hardware.snapshot, s.models_dir)
        rec = recommend_tier(HwView.from_snapshot(snap))
        items = [dict(catalog_mod.get(i) or {}) for i in catalog_mod.BUNDLES[rec["tier"]]]
        checks = []
        gpu = rec["gpu"]
        if gpu:
            checks.append({"name": "Видеокарта", "ok": True, "detail": f"{gpu['name']}, {gpu['vram_total_mb']} МБ, "
                                                                       f"{gpu.get('architecture') or ''}"})
            checks.append({"name": "Драйвер NVIDIA", "ok": bool(hardware.driver_version),
                           "detail": f"{hardware.driver_version or 'не определён'}, CUDA {hardware.cuda_driver_version or '—'}"})
            cc = gpu.get("compute_capability")
            if cc and float(cc) >= 12.0:
                drv = hardware.cuda_driver_version or "0"
                ok = float(drv) >= 12.8 if drv.replace(".", "").isdigit() else False
                checks.append({"name": "Поддержка Blackwell", "ok": ok,
                               "detail": "Драйвер поддерживает CUDA 12.8+" if ok else
                               "Обновите драйвер NVIDIA до версии 570 или новее"})
        else:
            checks.append({"name": "Видеокарта NVIDIA", "ok": False, "detail": "Не найдена — будет использован процессор"})
        disk = snap.get("disk") or {}
        total_mb = sum(i.get("approx_size_mb", 0) for i in items)
        checks.append({"name": "Свободное место", "ok": (disk.get("free_mb") or 0) > total_mb * 1.2 + 4000,
                       "detail": f"{disk.get('free_mb', '—')} МБ свободно, комплекту нужно ≈{total_mb} МБ"})
        checks.append({"name": "Оперативная память", "ok": snap["ram_total_mb"] >= 8000, "detail": f"{snap['ram_total_mb']} МБ"})
        return {"hardware": snap, "recommendation": rec, "bundle": items, "bundle_total_mb": total_mb,
                "checks": checks, "runtimes": ctx.runtimes.status()}

    @app.post("/api/onboarding/complete")
    async def onboarding_complete():
        s.update({"onboarding_done": True})
        return {"ok": True}

    @app.post("/api/selftest")
    async def selftest():
        """Реальная проверка работоспособности установленных компонентов."""
        results = []
        exe = ctx.runtimes.llama_server_path()
        results.append({"name": "llama.cpp", "ok": bool(exe), "detail": str(exe) if exe else "не установлен"})
        llms = ctx.models.installed("llm")
        if exe and llms:
            try:
                t0 = time.monotonic()
                txt = await ctx.llm.complete(llms[0]["id"], [{"role": "user", "content": "Ответь одним словом: столица Франции?"}],
                                             max_tokens=24, temperature=0,
                                             extra={"chat_template_kwargs": {"enable_thinking": False}})
                results.append({"name": f"Генерация текста ({llms[0]['name']})", "ok": bool(txt.strip()),
                                "detail": f"«{txt.strip()[:60]}» за {time.monotonic() - t0:.1f} с, "
                                          f"{ctx.llm.stats.get('last_tps')} ток/с"})
            except Exception as e:  # noqa: BLE001
                results.append({"name": "Генерация текста", "ok": False, "detail": str(e)[:400]})
        results.append({"name": "ComfyUI", "ok": ctx.runtimes.comfy_dir() is not None,
                        "detail": str(ctx.runtimes.comfy_dir() or "не установлен")})
        vs = ctx.voice.stt_available()
        results.append({"name": "Распознавание речи", "ok": vs["library"] and bool(vs["models"]),
                        "detail": f"библиотека: {'да' if vs['library'] else 'нет'}, моделей: {len(vs['models'])}"})
        results.append({"name": "Синтез речи", "ok": bool(ctx.voice.voices()), "detail": f"голосов: {len(ctx.voice.voices())}"})
        return results

    # ========================================================= статический UI
    if static_dir and static_dir.exists():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")

    return app


def _apply_history_policy(ctx: Context) -> None:
    """Политика хранения истории: удаление при запуске или по сроку давности."""
    s = ctx.settings
    if not s.get("history.save", True):
        ctx.db.delete_all_chats()
        return
    days = int(s.get("history.retention_days") or 0)
    if days > 0:
        cutoff = time.time() - days * 86400
        for c in ctx.db.query("SELECT id FROM chats WHERE updated_at < ? AND pinned=0", (cutoff,)):
            ctx.db.delete_chat(c["id"])


mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
__all__ = ["create_app", "build_context", "Context", "json"]
