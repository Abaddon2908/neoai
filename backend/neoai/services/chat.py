"""Оркестратор диалога: выбор модели, сборка контекста (память, документы, веб), потоковая генерация,
агентный режим программирования с подтверждением действий."""
from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator

from .. import router
from ..db import Database
from ..events import bus
from ..hardware import hardware
from .files import DocumentStore
from .memory import MemoryStore
from .web import SYSTEM_GUARD, WebError, WebSearch, format_sources
from .workspace import TOOLS, PendingActions, Workspace, WorkspaceError, detect_project

BASE_SYSTEM = (
    "Ты — NeoAI, локальный ИИ-помощник, работающий полностью на компьютере пользователя. "
    "Отвечай на языке пользователя (по умолчанию — по-русски), точно и по делу. Используй Markdown: заголовки, списки, "
    "таблицы, блоки кода с указанием языка. Если не знаешь ответа или данных недостаточно — честно скажи об этом. "
    "Не выдумывай факты, ссылки и результаты выполнения кода."
)
CODE_SYSTEM = (
    "Ты работаешь в режиме программирования. Особое внимание: Java, Minecraft (Fabric, Forge, NeoForge, Paper), "
    "Maven, Gradle, Python, JavaScript, TypeScript, PHP, HTML/CSS, SQL, C#. Пиши рабочий, полный код без заглушек. "
    "Перед изменением изучи нужные файлы. Изменения файлов и команды выполняются только после подтверждения "
    "пользователем — предлагай их через инструменты, а не проси пользователя копировать код вручную. "
    "Анализируя логи и ошибки, указывай причину, файл и строку."
)
MAX_TOOL_STEPS = 12
TITLE_LEN = 60


def sse(obj: dict) -> str:
    return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"


class ChatService:
    def __init__(self, settings, db: Database, llm, models, docs: DocumentStore, memory: MemoryStore,
                 web: WebSearch, images, actions: PendingActions):
        self.settings = settings
        self.db = db
        self.llm = llm
        self.models = models
        self.docs = docs
        self.memory = memory
        self.web = web
        self.images = images
        self.actions = actions
        self.cancel_flags: dict[str, bool] = {}

    # ------------------------------------------------------------ выбор модели
    def choose_model(self, requested: str | None, task: str) -> tuple[dict | None, str]:
        installed = self.models.installed()
        from ..engines.llm import ollama_models  # noqa: F401  (ollama добавляется в списках API)

        if requested and requested != "auto":
            if requested.startswith("ollama:"):
                return {"id": requested, "name": requested.split(":", 1)[1], "kind": "llm", "meta": {}}, "manual"
            m = next((x for x in installed if x["id"] == requested), None)
            if m:
                return m, "manual"
        gpus = hardware.gpus()
        vram = max((g.vram_total_mb or 0) for g in gpus) if gpus else 0
        default = self.settings.get("default_model")
        return router.pick_model(task, installed, vram, None if default == "auto" else default), "auto"

    # --------------------------------------------------------------- основной поток
    async def run(self, chat_id: str, user_text: str, *, model: str | None = None, attachments: list[dict] | None = None,
                  web: bool = False, deep: bool = False, regenerate: bool = False,
                  edit_message_id: str | None = None) -> AsyncIterator[str]:
        chat = self.db.get_chat(chat_id)
        if not chat:
            yield sse({"type": "error", "message": "Чат не найден"})
            return
        attachments = attachments or []
        self.cancel_flags[chat_id] = False

        # --- подготовка истории
        if edit_message_id:
            self.db.update_message(edit_message_id, content=user_text)
            self.db.delete_messages_after(chat_id, edit_message_id)
            msg = self.db.get_message(edit_message_id)
            attachments = msg["attachments"] if msg else attachments
        elif regenerate:
            msgs = self.db.list_messages(chat_id)
            while msgs and msgs[-1]["role"] != "user":
                self.db.delete_messages_after(chat_id, msgs[-1]["id"], inclusive=True)
                msgs.pop()
            if not msgs:
                yield sse({"type": "error", "message": "Нет сообщения для повторной генерации"})
                return
            user_text = msgs[-1]["content"]
            attachments = msgs[-1]["attachments"]
        else:
            um = self.db.add_message(chat_id, "user", user_text, attachments)
            yield sse({"type": "user_saved", "message": um})
            if chat["title"] in ("Новый чат", "") and user_text.strip():
                title = re.sub(r"\s+", " ", user_text.strip())[:TITLE_LEN]
                self.db.update_chat(chat_id, title=title)
                yield sse({"type": "title", "title": title})

        images = [a for a in attachments if a.get("type") == "image"]
        doc_ids = [a["doc_id"] for a in attachments if a.get("type") == "document" and a.get("doc_id")]
        task = router.classify(user_text, bool(images), chat["mode"], deep)
        yield sse({"type": "task", "task": task, "label": router.TASK_LABELS.get(task, task)})

        # --- явная просьба запомнить = разрешение пользователя
        remember = self.memory.explicit_request(user_text)
        if remember and self.settings.get("memory.enabled"):
            item = self.memory.add(remember, "fact", source_chat=chat_id)
            yield sse({"type": "memory_saved", "item": item})

        # --- генерация изображения из чата
        if task == "image_gen" and (model in (None, "auto")):
            async for chunk in self._image_from_chat(chat_id, user_text):
                yield chunk
            return

        m, how = self.choose_model(model, task)
        if not m:
            need = "мультимодальную модель (анализ изображений)" if task == "vision" else "языковую модель"
            text = (f"Не установлена подходящая модель. Установите {need} в разделе «Библиотека нейросетей» "
                    f"или пройдите мастер первого запуска.")
            am = self.db.add_message(chat_id, "assistant", text, meta={"error": True})
            yield sse({"type": "error", "message": text, "saved": am})
            return
        if images and not (m["id"].startswith("ollama:") or m.get("meta", {}).get("mmproj")):
            text = f"Модель «{m['name']}» не умеет анализировать изображения. Выберите мультимодальную модель или режим «Авто»."
            am = self.db.add_message(chat_id, "assistant", text, meta={"error": True})
            yield sse({"type": "error", "message": text, "saved": am})
            return
        yield sse({"type": "model", "id": m["id"], "name": m["name"], "selection": how})

        # --- контекст
        system_parts = [BASE_SYSTEM, f"Текущая дата: {datetime.now().strftime('%Y-%m-%d')}."]
        if self.settings.get("memory.enabled"):
            mb = self.memory.prompt_block(user_text, int(self.settings.get("memory.max_in_prompt") or 12))
            if mb:
                system_parts.append(mb)
        workspace = None
        if chat["mode"] == "code":
            system_parts.append(CODE_SYSTEM)
            if chat.get("workspace"):
                try:
                    workspace = Workspace(chat["workspace"], chat["workspace"] in (self.settings.get("code.trusted_folders") or []))
                    info = detect_project(workspace.root)
                    system_parts.append(
                        f"Открыта папка проекта: {workspace.root}\nТип проекта: {', '.join(info['types']) or 'не определён'}\n"
                        + ("\n".join(info["hints"]) + "\n" if info["hints"] else "")
                        + f"Структура (сокращённо):\n{workspace.tree_text(2)[:4000]}")
                except WorkspaceError as e:
                    yield sse({"type": "notice", "message": str(e)})
        if doc_ids:
            yield sse({"type": "status", "message": "Поиск по документам…"})
            embed = self.llm.embed if self.models.installed("embedding") else None
            ctx = await self.docs.context_for(doc_ids, user_text, embed_fn=embed)
            if ctx:
                system_parts.append("Содержимое прикреплённых пользователем документов (используй его для ответа, "
                                    "указывай источник фрагмента):\n" + ctx)
        sources = None
        if web:
            if not self.settings.get("internet.enabled"):
                yield sse({"type": "notice", "message": "Доступ в интернет отключён в настройках — поиск пропущен"})
            else:
                yield sse({"type": "status", "message": "Поиск в интернете…"})
                try:
                    query = await self._search_query(m["id"], user_text) if deep else user_text[:300]
                    research = await self.web.research(query, pages=5 if deep else int(self.settings.get("internet.fetch_pages") or 3),
                                                       limit=int(self.settings.get("internet.max_results") or 6))
                    sources = [{k: s[k] for k in ("n", "title", "url", "date", "fetched")} for s in research["sources"]]
                    yield sse({"type": "sources", "sources": sources})
                    system_parts.append(SYSTEM_GUARD + "\n" + format_sources(research))
                except WebError as e:
                    yield sse({"type": "notice", "message": str(e)})
        if deep:
            system_parts.append("Режим углублённого анализа: рассуждай последовательно, проверяй промежуточные выводы, "
                                "рассмотри альтернативы и в конце дай чёткий итог.")

        history = self._history_messages(chat_id, limit_chars=60000 if deep else 30000)
        messages = [{"role": "system", "content": "\n\n".join(system_parts)}, *history]
        if images:
            self._attach_images(messages, images)

        extra: dict[str, Any] = {}
        name_l = (m.get("name") or "").lower()
        if "qwen3" in name_l:
            extra["chat_template_kwargs"] = {"enable_thinking": bool(deep or task == "reasoning")}
        want_ctx = 16384 if (deep or doc_ids or web or chat["mode"] == "code") else None
        temperature = 0.2 if chat["mode"] == "code" else (0.5 if deep else 0.7)

        tools = TOOLS if workspace else None
        assistant_text = ""
        reasoning_text = ""
        meta: dict[str, Any] = {"model": m["id"], "model_name": m["name"], "task": task}
        if sources:
            meta["sources"] = sources
        tool_log: list[dict] = []
        t0 = time.monotonic()
        try:
            yield sse({"type": "status", "message": "Загрузка модели…" if not self._is_loaded(m["id"]) else "Генерация…"})
            for step in range(MAX_TOOL_STEPS):
                calls = None
                async for ev in self.llm.chat_stream(m["id"], messages, temperature=temperature, tools=tools,
                                                     extra=extra, want_ctx=want_ctx):
                    if self.cancel_flags.get(chat_id):
                        raise asyncio.CancelledError()
                    if ev["type"] == "delta":
                        assistant_text += ev["text"]
                        yield sse({"type": "delta", "text": ev["text"]})
                    elif ev["type"] == "reasoning":
                        reasoning_text += ev["text"]
                        yield sse({"type": "reasoning", "text": ev["text"]})
                    elif ev["type"] == "tool_calls":
                        calls = ev["calls"]
                    elif ev["type"] == "done":
                        meta["stats"] = ev["stats"]
                        yield sse({"type": "stats", "stats": ev["stats"]})
                if not calls or not workspace:
                    break
                messages.append({"role": "assistant", "content": assistant_text or None,
                                 "tool_calls": [{"id": c["id"] or f"call_{step}_{i}", "type": "function",
                                                 "function": {"name": c["name"], "arguments": c["arguments"]}}
                                                for i, c in enumerate(calls)]})
                for i, c in enumerate(calls):
                    result = None
                    async for item in self._run_tool(workspace, chat_id, c):
                        if isinstance(item, str):
                            yield item
                        else:
                            result = item
                    tool_log.append({"name": c["name"], "args": _safe_json(c["arguments"]), "result": (result or "")[:2000]})
                    messages.append({"role": "tool", "tool_call_id": c["id"] or f"call_{step}_{i}", "content": result or ""})
                if assistant_text and not assistant_text.endswith("\n"):
                    assistant_text += "\n\n"
                    yield sse({"type": "delta", "text": "\n\n"})
        except asyncio.CancelledError:
            meta["stopped"] = True
        except Exception as e:  # noqa: BLE001
            meta["error"] = str(e)
            yield sse({"type": "error", "message": str(e)})
        finally:
            meta["elapsed_s"] = round(time.monotonic() - t0, 2)
            if reasoning_text:
                meta["reasoning"] = reasoning_text
            if tool_log:
                meta["tools"] = tool_log
            if assistant_text or reasoning_text or meta.get("error"):
                am = self.db.add_message(chat_id, "assistant", assistant_text or (f"⚠️ {meta.get('error')}" if meta.get("error") else ""),
                                         meta=meta)
                yield sse({"type": "done", "message": am})
            else:
                yield sse({"type": "done", "message": None})
            self.cancel_flags.pop(chat_id, None)

        # --- предложения для памяти (только предложения — сохраняются после подтверждения)
        if (assistant_text and not remember and self.settings.get("memory.enabled") and self.settings.get("memory.auto_suggest")
                and _memory_signal(user_text)):
            try:
                raw = await self.llm.complete(m["id"], self.memory.extraction_prompt(user_text, assistant_text),
                                              temperature=0.1, max_tokens=300,
                                              extra={"chat_template_kwargs": {"enable_thinking": False}} if "qwen3" in name_l else None)
                for s in self.memory.parse_extraction(raw):
                    item = self.memory.add(s["content"], s["category"], status="suggested", source_chat=chat_id)
                    if item["status"] == "suggested":
                        yield sse({"type": "memory_suggestion", "item": item})
                        bus.publish("memory_suggestion", item=item)
            except Exception:  # noqa: BLE001 — предложения памяти не должны ломать ответ
                pass

    def _is_loaded(self, model_id: str) -> bool:
        st = self.llm.status()
        return st["loaded"] and st["model_id"] == model_id

    def _history_messages(self, chat_id: str, limit_chars: int) -> list[dict]:
        msgs = self.db.list_messages(chat_id)
        out: list[dict] = []
        total = 0
        for msg in reversed(msgs):
            if msg["role"] not in ("user", "assistant") or msg["meta"].get("error"):
                continue
            content = msg["content"]
            if msg["meta"].get("image_result"):
                content = "[Сгенерировано изображение по запросу пользователя]"
            total += len(content)
            if total > limit_chars and out:
                break
            out.append({"role": msg["role"], "content": content})
        out.reverse()
        while out and out[0]["role"] != "user":
            out.pop(0)
        return out

    def _attach_images(self, messages: list[dict], images: list[dict]) -> None:
        last = next(m for m in reversed(messages) if m["role"] == "user")
        parts: list[dict] = [{"type": "text", "text": last["content"] or "Опиши изображение."}]
        for im in images:
            p = Path(im["path"])
            if p.exists():
                mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
                parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}"}})
        last["content"] = parts

    async def _search_query(self, model_id: str, text: str) -> str:
        try:
            q = await self.llm.complete(model_id, [
                {"role": "system", "content": "Сформулируй один короткий поисковый запрос (до 12 слов) для поисковой системы. "
                                              "Ответь только запросом, без кавычек и пояснений."},
                {"role": "user", "content": text[:2000]}], temperature=0.1, max_tokens=40,
                extra={"chat_template_kwargs": {"enable_thinking": False}})
            q = re.sub(r"<think>.*?</think>", "", q, flags=re.S).strip().strip('"').splitlines()[0][:200]
            return q or text[:300]
        except Exception:  # noqa: BLE001
            return text[:300]

    # ---------------------------------------------------------------- инструменты
    async def _run_tool(self, ws: Workspace, chat_id: str, call: dict) -> AsyncIterator[Any]:
        name = call["name"]
        args = _safe_json(call["arguments"])
        yield sse({"type": "tool", "name": name, "args": _trim_args(args)})
        try:
            if name == "list_dir":
                tree = ws.tree(args.get("path") or ".", max_depth=int(args.get("depth") or 2), max_entries=500)
                yield "\n".join("  " * e["depth"] + e["name"] + ("/" if e["dir"] else "") for e in tree) or "(пусто)"
            elif name == "read_file":
                yield ws.read(args["path"], int(args.get("start") or 1), args.get("end"))
            elif name == "search_code":
                hits = ws.search(args["pattern"], args.get("glob") or "*", bool(args.get("regex")))
                yield "\n".join(f"{h['path']}:{h['line']}: {h['text']}" for h in hits) or "Ничего не найдено"
            elif name in ("write_file", "replace_in_file"):
                if name == "write_file":
                    content = args["content"]
                    preview = ws.diff(args["path"], content)
                else:
                    content, preview = ws.replace_preview(args["path"], args["old"], args["new"])
                if not preview["diff"]:
                    yield "Изменений нет — содержимое совпадает"
                    return
                approved = ws.trusted
                if not approved:
                    item = self.actions.create("write_file", {"chat_id": chat_id, "workspace": str(ws.root), **preview})
                    yield sse({"type": "action_request", "action": self.actions.public(item)})
                    decision = await self.actions.wait(item)
                    approved = decision.get("approved")
                    if decision.get("remember") and approved:
                        trusted = set(self.settings.get("code.trusted_folders") or [])
                        trusted.add(str(ws.root))
                        self.settings.update({"code": {"trusted_folders": sorted(trusted)}})
                        ws.trusted = True
                    yield sse({"type": "action_result", "id": item["id"], "approved": bool(approved)})
                if approved:
                    res = ws.write(args["path"], content)
                    yield sse({"type": "file_written", **res})
                    yield f"Файл {res['path']} сохранён ({res['bytes']} байт)."
                else:
                    yield "Пользователь отклонил изменение файла. Спроси, что исправить."
            elif name == "run_command":
                cmd = str(args["command"]).strip()
                item = self.actions.create("run_command", {"chat_id": chat_id, "workspace": str(ws.root), "command": cmd})
                yield sse({"type": "action_request", "action": self.actions.public(item)})
                decision = await self.actions.wait(item)
                yield sse({"type": "action_result", "id": item["id"], "approved": bool(decision.get("approved"))})
                if not decision.get("approved"):
                    yield "Пользователь отклонил выполнение команды."
                    return
                queue: asyncio.Queue = asyncio.Queue()

                async def on_out(line: str) -> None:
                    await queue.put(line)

                task = asyncio.create_task(ws.run(cmd, int(self.settings.get("code.command_timeout_s") or 600), on_out))
                while not task.done() or not queue.empty():
                    try:
                        line = await asyncio.wait_for(queue.get(), 0.25)
                        yield sse({"type": "terminal", "text": line})
                    except asyncio.TimeoutError:
                        continue
                res = task.result()
                yield sse({"type": "terminal_done", "exit_code": res["exit_code"], "duration_s": res["duration_s"]})
                yield (f"Команда: {cmd}\nКод выхода: {res['exit_code']}{' (таймаут)' if res['timed_out'] else ''}\n"
                       f"Вывод (конец):\n{res['output'][-12000:]}")
            else:
                yield f"Неизвестный инструмент: {name}"
        except (WorkspaceError, KeyError, ValueError, OSError) as e:
            yield f"Ошибка: {e}"

    # --------------------------------------------------------- изображение из чата
    async def _image_from_chat(self, chat_id: str, text: str) -> AsyncIterator[str]:
        yield sse({"type": "status", "message": "Подготовка промпта…"})
        prompt = text
        if re.search(r"[а-яё]", text, re.I):
            llm = router.pick_model("chat", self.models.installed())
            if llm:
                try:
                    prompt = await self.llm.complete(llm["id"], [
                        {"role": "system", "content": "Преобразуй просьбу пользователя в промпт для Stable Diffusion на английском: "
                                                      "перечисли объект, детали, стиль, освещение через запятую. Ответь только промптом."},
                        {"role": "user", "content": text}], temperature=0.3, max_tokens=150,
                        extra={"chat_template_kwargs": {"enable_thinking": False}})
                    prompt = re.sub(r"<think>.*?</think>", "", prompt, flags=re.S).strip().strip('"')
                    await self.llm.unload()  # освобождаем VRAM для генерации
                except Exception:  # noqa: BLE001
                    prompt = text
        yield sse({"type": "status", "message": "Генерация изображения…"})
        queue: asyncio.Queue = asyncio.Queue()

        async def on_progress(p: dict) -> None:
            await queue.put(p)

        task = asyncio.create_task(self.images.generate({"prompt": prompt, "preset": "auto"}, on_progress))
        while not task.done() or not queue.empty():
            try:
                p = await asyncio.wait_for(queue.get(), 0.3)
                yield sse({"type": "image_progress", **p})
            except asyncio.TimeoutError:
                continue
        try:
            res = task.result()
        except Exception as e:  # noqa: BLE001
            am = self.db.add_message(chat_id, "assistant", f"⚠️ {e}", meta={"error": True})
            yield sse({"type": "error", "message": str(e), "saved": am})
            return
        content = f"Готово: {len(res['images'])} изобр. за {res['elapsed_s']} с.\n\n*Промпт:* {prompt}"
        am = self.db.add_message(chat_id, "assistant", content,
                                 attachments=[{"type": "generated_image", "gallery_id": i["id"]} for i in res["images"]],
                                 meta={"image_result": True, "params": res["params"], "elapsed_s": res["elapsed_s"],
                                       "peak_vram_mb": res["peak_vram_mb"]})
        yield sse({"type": "done", "message": am})


def _safe_json(s: Any) -> dict:
    if isinstance(s, dict):
        return s
    try:
        v = json.loads(s or "{}")
        return v if isinstance(v, dict) else {}
    except json.JSONDecodeError:
        return {}


def _trim_args(a: dict) -> dict:
    return {k: (v[:300] + "…" if isinstance(v, str) and len(v) > 300 else v) for k, v in a.items()}


def _memory_signal(text: str) -> bool:
    return bool(re.search(r"\b(я|мне|мой|моя|мои|меня|предпочитаю|люблю|всегда|никогда|используй|мой проект|работаю|"
                          r"i am|i'm|my|prefer|always|never)\b", text or "", re.I))
