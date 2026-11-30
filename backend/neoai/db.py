"""Локальная база данных SQLite (чаты, память, документы, галерея, модели)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'chat',
    workspace TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    attachments TEXT NOT NULL DEFAULT '[]',
    meta TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id, created_at);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content, chat_id UNINDEXED, message_id UNINDEXED, tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS memory (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL DEFAULT 'fact',
    content TEXT NOT NULL,
    source_chat TEXT,
    status TEXT NOT NULL DEFAULT 'active',  -- active | suggested
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    content, memory_id UNINDEXED, tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    mime TEXT,
    size INTEGER,
    kind TEXT,
    chars INTEGER NOT NULL DEFAULT 0,
    chunks INTEGER NOT NULL DEFAULT 0,
    embedded INTEGER NOT NULL DEFAULT 0,
    summary TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    text TEXT NOT NULL,
    location TEXT,
    embedding BLOB
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id, idx);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, chunk_id UNINDEXED, doc_id UNINDEXED, tokenize='unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS gallery (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    prompt TEXT,
    params TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS installed_models (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,           -- llm | vision | embedding | image | lora | vae | controlnet | upscale | stt | tts | rembg
    files TEXT NOT NULL,          -- JSON список путей
    catalog_id TEXT,
    meta TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def new_id() -> str:
    return uuid.uuid4().hex


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._lock = threading.RLock()
        with self._lock:
            self.conn.executescript(SCHEMA)

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            self._local.conn = c
        return c

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.conn.execute(sql, tuple(params))
            self.conn.commit()
            return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    # --- kv -------------------------------------------------------------------
    def kv_get(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(row["value"]) if row else default

    def kv_set(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    # --- чаты -----------------------------------------------------------------
    def create_chat(self, title: str = "Новый чат", mode: str = "chat", workspace: str | None = None) -> dict:
        now = time.time()
        cid = new_id()
        self.execute(
            "INSERT INTO chats(id,title,mode,workspace,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (cid, title, mode, workspace, now, now),
        )
        return self.get_chat(cid)

    def get_chat(self, chat_id: str) -> dict | None:
        return self.one("SELECT * FROM chats WHERE id=?", (chat_id,))

    def list_chats(self, query: str | None = None, mode: str | None = None, limit: int = 200) -> list[dict]:
        if query:
            fts = _fts_query(query)
            ids = (
                [r["chat_id"] for r in self.query(
                    "SELECT DISTINCT chat_id FROM messages_fts WHERE messages_fts MATCH ? LIMIT 200", (fts,))]
                if fts else []
            )
            like = f"%{query}%"
            rows = self.query("SELECT * FROM chats WHERE title LIKE ? ORDER BY updated_at DESC", (like,))
            seen = {r["id"] for r in rows}
            if ids:
                marks = ",".join("?" * len(ids))
                for r in self.query(f"SELECT * FROM chats WHERE id IN ({marks}) ORDER BY updated_at DESC", ids):
                    if r["id"] not in seen:
                        rows.append(r)
            return rows[:limit]
        if mode:
            return self.query("SELECT * FROM chats WHERE mode=? ORDER BY pinned DESC, updated_at DESC LIMIT ?", (mode, limit))
        return self.query("SELECT * FROM chats ORDER BY pinned DESC, updated_at DESC LIMIT ?", (limit,))

    def update_chat(self, chat_id: str, **fields: Any) -> dict | None:
        allowed = {k: v for k, v in fields.items() if k in {"title", "pinned", "workspace", "mode"}}
        if allowed:
            sets = ",".join(f"{k}=?" for k in allowed)
            self.execute(f"UPDATE chats SET {sets}, updated_at=? WHERE id=?", (*allowed.values(), time.time(), chat_id))
        return self.get_chat(chat_id)

    def delete_chat(self, chat_id: str) -> None:
        self.execute("DELETE FROM messages_fts WHERE chat_id=?", (chat_id,))
        self.execute("DELETE FROM chats WHERE id=?", (chat_id,))

    def delete_all_chats(self) -> None:
        self.execute("DELETE FROM messages_fts")
        self.execute("DELETE FROM chats")

    # --- сообщения ------------------------------------------------------------
    def add_message(self, chat_id: str, role: str, content: str, attachments: list | None = None,
                    meta: dict | None = None) -> dict:
        mid = new_id()
        now = time.time()
        self.execute(
            "INSERT INTO messages(id,chat_id,role,content,attachments,meta,created_at) VALUES(?,?,?,?,?,?,?)",
            (mid, chat_id, role, content, json.dumps(attachments or [], ensure_ascii=False),
             json.dumps(meta or {}, ensure_ascii=False), now),
        )
        self.execute("INSERT INTO messages_fts(content,chat_id,message_id) VALUES(?,?,?)", (content, chat_id, mid))
        self.execute("UPDATE chats SET updated_at=? WHERE id=?", (now, chat_id))
        return self.get_message(mid)

    def get_message(self, mid: str) -> dict | None:
        row = self.one("SELECT * FROM messages WHERE id=?", (mid,))
        return _decode_message(row) if row else None

    def list_messages(self, chat_id: str) -> list[dict]:
        return [_decode_message(r) for r in
                self.query("SELECT * FROM messages WHERE chat_id=? ORDER BY created_at, rowid", (chat_id,))]

    def update_message(self, mid: str, content: str | None = None, meta: dict | None = None) -> dict | None:
        if content is not None:
            self.execute("UPDATE messages SET content=? WHERE id=?", (content, mid))
            self.execute("UPDATE messages_fts SET content=? WHERE message_id=?", (content, mid))
        if meta is not None:
            self.execute("UPDATE messages SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), mid))
        return self.get_message(mid)

    def delete_messages_after(self, chat_id: str, mid: str, inclusive: bool = False) -> None:
        msg = self.one("SELECT created_at, rowid FROM messages WHERE id=?", (mid,))
        if not msg:
            return
        op = ">=" if inclusive else ">"
        ids = [r["id"] for r in self.query(
            f"SELECT id FROM messages WHERE chat_id=? AND (created_at {op} ?)", (chat_id, msg["created_at"]))]
        if not inclusive:
            ids = [i for i in ids if i != mid]
        for i in ids:
            self.execute("DELETE FROM messages_fts WHERE message_id=?", (i,))
            self.execute("DELETE FROM messages WHERE id=?", (i,))


def _decode_message(row: dict) -> dict:
    row = dict(row)
    row["attachments"] = json.loads(row.get("attachments") or "[]")
    row["meta"] = json.loads(row.get("meta") or "{}")
    return row


def _fts_query(text: str) -> str:
    """Безопасно превращает пользовательский текст в FTS5-запрос (OR по словам, префиксный поиск)."""
    import re

    words = [w for w in re.findall(r"\w+", text.lower()) if len(w) > 1][:24]
    return " OR ".join(f'"{w}"*' for w in words)


fts_query = _fts_query
