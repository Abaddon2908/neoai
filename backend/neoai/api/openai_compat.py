"""Локальный API, совместимый с форматом OpenAI: /v1/models, /v1/chat/completions, /v1/embeddings,
/v1/images/generations, /v1/audio/transcriptions, /v1/audio/speech.

Безопасность: по умолчанию слушает только 127.0.0.1. Внешний доступ включается отдельно и требует API-ключей.
Запросы из браузера с посторонним Origin отклоняются (защита от вредоносных сайтов).
"""
from __future__ import annotations

import base64
import hmac
import json
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .. import router


def create_openai_app(ctx) -> FastAPI:
    app = FastAPI(title="NeoAI OpenAI-compatible API", docs_url="/docs", redoc_url=None)
    settings = ctx.settings

    @app.middleware("http")
    async def guard(request: Request, call_next):
        cfg = settings.get("api")
        if not cfg.get("enabled"):
            return JSONResponse({"error": {"message": "Локальный API отключён в настройках"}}, 503)
        origin = request.headers.get("origin")
        if origin and origin not in (cfg.get("allowed_origins") or []):
            return JSONResponse({"error": {"message": f"Origin {origin} не разрешён"}}, 403)
        keys = [k for k in (cfg.get("api_keys") or []) if k]
        if keys or cfg.get("external_access"):
            auth = request.headers.get("authorization", "")
            token = auth[7:] if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "")
            if not keys or not any(hmac.compare_digest(token, k) for k in keys):
                return JSONResponse({"error": {"message": "Неверный API-ключ", "type": "invalid_api_key"}}, 401)
        resp = await call_next(request)
        if origin:
            resp.headers["Access-Control-Allow-Origin"] = origin
        return resp

    @app.options("/{path:path}")
    async def preflight(path: str, request: Request):
        origin = request.headers.get("origin", "")
        return Response(headers={"Access-Control-Allow-Origin": origin,
                                 "Access-Control-Allow-Headers": "authorization, content-type, x-api-key",
                                 "Access-Control-Allow-Methods": "GET, POST, OPTIONS"})

    @app.get("/v1/models")
    async def models():
        from ..engines.llm import ollama_models

        data = [{"id": "auto", "object": "model", "owned_by": "neoai", "created": 0}]
        for m in ctx.models.installed():
            data.append({"id": m["id"], "object": "model", "owned_by": "local", "created": int(m["created_at"]),
                         "neoai": {"name": m["name"], "kind": m["kind"]}})
        for m in await ollama_models():
            data.append({"id": m["id"], "object": "model", "owned_by": "ollama", "created": 0})
        return {"object": "list", "data": data}

    def _resolve(model: str, messages: list[dict]) -> str:
        if model and model != "auto":
            return model
        text = ""
        has_img = False
        for m in messages:
            if m.get("role") == "user":
                c = m.get("content")
                if isinstance(c, list):
                    has_img = has_img or any(p.get("type") == "image_url" for p in c)
                    text = " ".join(p.get("text", "") for p in c if p.get("type") == "text")
                else:
                    text = c or ""
        task = router.classify(text, has_img)
        if task == "image_gen":
            task = "chat"
        picked = router.pick_model(task, ctx.models.installed())
        if not picked:
            raise HTTPException(404, "Нет установленной подходящей модели")
        return picked["id"]

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        body = await request.json()
        messages = body.get("messages") or []
        model = _resolve(body.get("model", "auto"), messages)
        stream = bool(body.get("stream"))
        kw = {"temperature": float(body.get("temperature", 0.7)), "max_tokens": body.get("max_tokens"),
              "tools": body.get("tools")}
        passthrough = {k: body[k] for k in ("top_p", "stop", "seed", "presence_penalty", "frequency_penalty",
                                            "response_format", "tool_choice", "chat_template_kwargs") if k in body}
        cid = "chatcmpl-" + uuid.uuid4().hex[:24]
        created = int(time.time())

        if stream:
            async def gen():
                try:
                    async for ev in ctx.llm.chat_stream(model, messages, extra=passthrough, **kw):
                        delta = {}
                        finish = None
                        if ev["type"] == "delta":
                            delta = {"content": ev["text"]}
                        elif ev["type"] == "reasoning":
                            delta = {"reasoning_content": ev["text"]}
                        elif ev["type"] == "tool_calls":
                            delta = {"tool_calls": [{"index": i, "id": c["id"] or f"call_{i}", "type": "function",
                                                     "function": {"name": c["name"], "arguments": c["arguments"]}}
                                                    for i, c in enumerate(ev["calls"])]}
                        elif ev["type"] == "done":
                            finish = ev.get("finish_reason") or "stop"
                        chunk = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                                 "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                        yield "data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n"
                except Exception as e:  # noqa: BLE001
                    yield "data: " + json.dumps({"error": {"message": str(e)}}, ensure_ascii=False) + "\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(gen(), media_type="text/event-stream")

        content, reasoning, calls, finish, stats = [], [], None, "stop", {}
        async for ev in ctx.llm.chat_stream(model, messages, extra=passthrough, **kw):
            if ev["type"] == "delta":
                content.append(ev["text"])
            elif ev["type"] == "reasoning":
                reasoning.append(ev["text"])
            elif ev["type"] == "tool_calls":
                calls = ev["calls"]
            elif ev["type"] == "done":
                finish = ev.get("finish_reason") or "stop"
                stats = ev.get("stats", {})
        msg: dict = {"role": "assistant", "content": "".join(content)}
        if reasoning:
            msg["reasoning_content"] = "".join(reasoning)
        if calls:
            msg["tool_calls"] = [{"id": c["id"] or f"call_{i}", "type": "function",
                                  "function": {"name": c["name"], "arguments": c["arguments"]}} for i, c in enumerate(calls)]
            finish = "tool_calls"
        return {"id": cid, "object": "chat.completion", "created": created, "model": model,
                "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
                "usage": {"completion_tokens": stats.get("last_tokens")}}

    @app.post("/v1/embeddings")
    async def embeddings(request: Request):
        body = await request.json()
        inp = body.get("input")
        texts = [inp] if isinstance(inp, str) else list(inp or [])
        vecs = await ctx.llm.embed(texts)
        if vecs is None:
            raise HTTPException(404, "Модель эмбеддингов не установлена")
        return {"object": "list", "model": ctx.llm.embed_model,
                "data": [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vecs)]}

    @app.post("/v1/images/generations")
    async def images(request: Request):
        body = await request.json()
        w, h = None, None
        if body.get("size") and "x" in str(body["size"]):
            w, h = (int(x) for x in str(body["size"]).split("x"))
        try:
            res = await ctx.images.generate({"prompt": body.get("prompt", ""), "count": int(body.get("n", 1)),
                                             "width": w, "height": h, "model": body.get("model"),
                                             "negative": body.get("negative_prompt", "")})
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, str(e)) from e
        data = []
        for im in res["images"]:
            b = Path(im["path"]).read_bytes()
            data.append({"b64_json": base64.b64encode(b).decode()} if body.get("response_format", "b64_json") == "b64_json"
                        else {"url": Path(im["path"]).as_uri()})
        return {"created": int(time.time()), "data": data}

    @app.post("/v1/audio/transcriptions")
    async def transcribe(file: UploadFile = File(...), language: str | None = Form(None), model: str | None = Form(None)):
        res = await ctx.voice.transcribe(await file.read(), language)
        return {"text": res["text"], "language": res["language"], "duration": res["duration_s"]}

    @app.post("/v1/audio/speech")
    async def speech(request: Request):
        body = await request.json()
        wav = await ctx.voice.synthesize(body.get("input", ""), body.get("voice"), body.get("speed"))
        return Response(wav, media_type="audio/wav")

    return app
