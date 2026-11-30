"""Интеграционные тесты с настоящим llama-server (llama.cpp) и крошечной GGUF-моделью со случайными весами.

Проверяется конвейер (запуск движка, потоковая генерация, API, эмбеддинги, остановка, повтор при OOM),
а не качество ответов. Пропускаются, если llama-server или тестовые модели недоступны.
"""
import asyncio
import json
import os
import shutil
from pathlib import Path

import pytest
from conftest import TESTMODELS

LLAMA = os.environ.get("NEOAI_LLAMA_SERVER") or shutil.which("llama-server")
pytestmark = pytest.mark.skipif(not LLAMA or not (TESTMODELS / "tiny-chat.gguf").exists(),
                                reason="нужен llama-server и tests/make_tiny_gguf.py")


@pytest.fixture()
def lctx(ctx, monkeypatch):
    monkeypatch.setenv("NEOAI_LLAMA_SERVER", LLAMA)
    m = ctx.models.import_local(str(TESTMODELS / "tiny-chat.gguf"), name="Tiny Chat")
    e = ctx.models.import_local(str(TESTMODELS / "tiny-embed.gguf"), kind="embedding", name="Tiny Embed")
    ctx.test_model_id = m["id"]
    ctx.test_embed_id = e["id"]
    yield ctx
    asyncio.run(ctx.llm.shutdown())


def test_llm_load_and_stream(lctx):
    async def run():
        cur = await lctx.llm.ensure_loaded(lctx.test_model_id)
        assert cur["params"].device == "cpu" or cur["params"].n_gpu_layers >= 0
        args_log = lctx.llm.server.log[0]
        assert "--jinja" in args_log and "-ngl" in args_log
        deltas, done = [], None
        async for ev in lctx.llm.chat_stream(lctx.test_model_id, [{"role": "user", "content": "Привет"}],
                                             max_tokens=24, temperature=0.8):
            if ev["type"] == "delta":
                deltas.append(ev["text"])
            if ev["type"] == "done":
                done = ev
        assert len(deltas) > 1, "ожидаются потоковые фрагменты"
        assert done["stats"]["last_tps"] and done["stats"]["last_tps"] > 0
        st = lctx.llm.status()
        assert st["loaded"] and st["process_rss_mb"] > 0
        # повторный ensure_loaded не перезапускает процесс
        pid = st["pid"]
        await lctx.llm.ensure_loaded(lctx.test_model_id)
        assert lctx.llm.status()["pid"] == pid
        await lctx.llm.unload()
        assert not lctx.llm.status()["loaded"]

    asyncio.run(run())


def test_oom_retry_reduces_params(lctx, monkeypatch):
    from neoai.engines import llm as llm_mod

    calls = {"n": 0}
    orig = llm_mod.LlamaServer.start

    async def flaky_start(self, args_fn, env, timeout=600):
        calls["n"] += 1
        if calls["n"] == 1:
            args_fn()
            raise llm_mod.EngineError("ggml_backend_cuda_buffer_type_alloc_buffer: allocating 4096 MiB: cudaMalloc failed: out of memory")
        return await orig(self, args_fn, env, timeout)

    monkeypatch.setattr(llm_mod.LlamaServer, "start", flaky_start)

    async def run():
        cur = await lctx.llm.ensure_loaded(lctx.test_model_id)
        assert calls["n"] == 2
        assert any(n.startswith("OOM:") for n in cur["params"].notes)

    asyncio.run(run())


def test_chat_api_flow(lctx):
    from fastapi.testclient import TestClient

    from neoai.app import create_app

    with TestClient(create_app(lctx)) as c:
        c.headers["x-neoai-token"] = "test-token"
        chat = c.post("/api/chats", json={}).json()

        def send(body):
            with c.stream("POST", f"/api/chats/{chat['id']}/send", json=body) as r:
                return [json.loads(l[5:]) for l in r.iter_lines() if l.startswith("data:")]

        ev = send({"text": "Расскажи о себе", "model": "auto"})
        types = [e["type"] for e in ev]
        assert "model" in types and "delta" in types and types[-1] == "done", types
        assert next(e for e in ev if e["type"] == "model")["selection"] == "auto"
        done = ev[-1]["message"]
        assert done["role"] == "assistant" and done["content"] and done["meta"]["stats"]["last_tps"] > 0
        msgs = c.get(f"/api/chats/{chat['id']}/messages").json()
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert c.get("/api/chats").json()[0]["title"] == "Расскажи о себе"
        # повторная генерация заменяет ответ
        ev = send({"regenerate": True, "model": lctx.test_model_id})
        assert ev[-1]["type"] == "done"
        msgs2 = c.get(f"/api/chats/{chat['id']}/messages").json()
        assert len(msgs2) == 2 and msgs2[1]["id"] != msgs[1]["id"]
        # редактирование отправленного сообщения
        ev = send({"text": "Новый вопрос", "edit_message_id": msgs[0]["id"], "model": lctx.test_model_id})
        msgs3 = c.get(f"/api/chats/{chat['id']}/messages").json()
        assert msgs3[0]["content"] == "Новый вопрос" and len(msgs3) == 2
        # явная просьба запомнить → запись памяти
        ev = send({"text": "Запомни, что я использую Paper 1.21", "model": lctx.test_model_id})
        assert any(e["type"] == "memory_saved" for e in ev)
        assert c.get("/api/memory", params={"q": "Paper"}).json()
        # мониторинг показывает реальную скорость
        mon = c.get("/api/monitor").json()
        assert mon["llm"]["loaded"] and mon["llm"]["stats"]["last_tps"] > 0
        # самопроверка выполняет реальную генерацию
        st = c.post("/api/selftest").json()
        assert st[0]["ok"] and st[1]["ok"], st


def test_stop_generation(lctx):
    async def run():
        chat = lctx.db.create_chat()
        n = 0
        async for chunk in lctx.chat.run(chat["id"], "Длинный ответ", model=lctx.test_model_id):
            ev = json.loads(chunk[5:])
            if ev["type"] == "delta":
                n += 1
                if n == 3:
                    lctx.chat.cancel_flags[chat["id"]] = True
        msgs = lctx.db.list_messages(chat["id"])
        assert msgs[-1]["meta"].get("stopped") is True

    asyncio.run(run())


def test_openai_compatible_api(lctx):
    from fastapi.testclient import TestClient

    from neoai.api.openai_compat import create_openai_app

    with TestClient(create_openai_app(lctx)) as c:
        ids = [m["id"] for m in c.get("/v1/models").json()["data"]]
        assert lctx.test_model_id in ids
        r = c.post("/v1/chat/completions", json={"model": lctx.test_model_id, "max_tokens": 16,
                                                 "messages": [{"role": "user", "content": "hi"}]}).json()
        assert r["object"] == "chat.completion" and r["choices"][0]["message"]["content"]
        with c.stream("POST", "/v1/chat/completions", json={"model": "auto", "stream": True, "max_tokens": 16,
                                                            "messages": [{"role": "user", "content": "hi"}]}) as s:
            lines = [l for l in s.iter_lines() if l.startswith("data:")]
        assert lines[-1] == "data: [DONE]"
        chunk = json.loads(lines[0][5:])
        assert chunk["object"] == "chat.completion.chunk"
        emb = c.post("/v1/embeddings", json={"input": ["привет мир", "hello"]}).json()
        assert len(emb["data"]) == 2 and len(emb["data"][0]["embedding"]) == 64


def test_rag_with_real_embeddings(lctx):
    from neoai.services.files import DocumentStore

    async def run():
        store = DocumentStore(lctx.db, lctx.settings.uploads_dir)
        text = "\n\n".join(f"Абзац {i}: " + "обычный текст " * 80 for i in range(15)) + "\n\nВольфрам плавится при 3422 °C."
        p = store.save_upload("doc.txt", text.encode())
        doc = store.ingest(p, "doc.txt")
        assert await store.embed_document(doc["id"], lctx.llm.embed)
        assert lctx.db.one("SELECT COUNT(*) AS n FROM chunks WHERE doc_id=? AND embedding IS NOT NULL", (doc["id"],))["n"] == doc["chunks"]
        hits = await store.search("вольфрам плавится", [doc["id"]], embed_fn=lctx.llm.embed)
        assert any("3422" in h["text"] for h in hits)

    asyncio.run(run())


def test_code_agent_tools_with_approval(lctx, tmp_path):
    """Инструменты агента: запись файла ждёт подтверждения пользователя; отказ — файл не меняется."""
    from neoai.services.workspace import Workspace

    proj = tmp_path / "p"
    proj.mkdir()
    (proj / "a.py").write_text("x = 1\n")
    ws = Workspace(str(proj))

    async def run(approve: bool):
        chat = lctx.db.create_chat(mode="code", workspace=str(proj))
        call = {"id": "c1", "name": "replace_in_file", "arguments": json.dumps({"path": "a.py", "old": "x = 1", "new": "x = 2"})}
        out = []

        async def consume():
            async for item in lctx.chat._run_tool(ws, chat["id"], call):
                out.append(item)

        t = asyncio.create_task(consume())
        for _ in range(100):
            await asyncio.sleep(0.02)
            if lctx.actions.list():
                break
        action = lctx.actions.list()[0]
        assert action["kind"] == "write_file" and "+x = 2" in action["payload"]["diff"]
        lctx.actions.resolve(action["id"], approve)
        await t
        return out

    asyncio.run(run(False))
    assert (proj / "a.py").read_text() == "x = 1\n"
    asyncio.run(run(True))
    assert (proj / "a.py").read_text() == "x = 2\n"
