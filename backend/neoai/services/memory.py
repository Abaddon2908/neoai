"""Постоянная память ИИ (локально, только с разрешения пользователя)."""
from __future__ import annotations

import json
import re
import time

from ..db import Database, fts_query, new_id

CATEGORIES = {
    "preference": "Предпочтения", "project": "Проекты", "instruction": "Инструкции",
    "technical": "Технические параметры", "decision": "Решения", "fact": "Факты",
}
EXPLICIT = re.compile(r"^\s*(запомни|запомните|remember)\b[\s,:—-]*(что\s+)?(.+)", re.I | re.S)


class MemoryStore:
    def __init__(self, db: Database):
        self.db = db

    def list(self, query: str | None = None, status: str | None = "active", category: str | None = None) -> list[dict]:
        if query:
            q = fts_query(query)
            if not q:
                return []
            rows = self.db.query(
                "SELECT m.* FROM memory_fts f JOIN memory m ON m.id=f.memory_id WHERE memory_fts MATCH ? "
                "ORDER BY rank LIMIT 100", (q,))
            like = self.db.query("SELECT * FROM memory WHERE content LIKE ? LIMIT 100", (f"%{query}%",))
            seen = {r["id"] for r in rows}
            rows += [r for r in like if r["id"] not in seen]
        else:
            rows = self.db.query("SELECT * FROM memory ORDER BY updated_at DESC")
        if status:
            rows = [r for r in rows if r["status"] == status]
        if category:
            rows = [r for r in rows if r["category"] == category]
        return rows

    def add(self, content: str, category: str = "fact", status: str = "active", source_chat: str | None = None) -> dict:
        content = content.strip()
        if not content:
            raise ValueError("Пустая запись")
        if category not in CATEGORIES:
            category = "fact"
        dup = self.db.one("SELECT * FROM memory WHERE lower(content)=lower(?)", (content,))
        if dup:
            return dup
        mid = new_id()
        now = time.time()
        self.db.execute("INSERT INTO memory(id,category,content,source_chat,status,created_at,updated_at) "
                        "VALUES(?,?,?,?,?,?,?)", (mid, category, content, source_chat, status, now, now))
        self.db.execute("INSERT INTO memory_fts(content,memory_id) VALUES(?,?)", (content, mid))
        return self.db.one("SELECT * FROM memory WHERE id=?", (mid,))  # type: ignore[return-value]

    def update(self, mid: str, content: str | None = None, category: str | None = None,
               status: str | None = None) -> dict | None:
        row = self.db.one("SELECT * FROM memory WHERE id=?", (mid,))
        if not row:
            return None
        content = content if content is not None else row["content"]
        category = category if category in CATEGORIES else row["category"]
        status = status or row["status"]
        self.db.execute("UPDATE memory SET content=?, category=?, status=?, updated_at=? WHERE id=?",
                        (content, category, status, time.time(), mid))
        self.db.execute("UPDATE memory_fts SET content=? WHERE memory_id=?", (content, mid))
        return self.db.one("SELECT * FROM memory WHERE id=?", (mid,))

    def delete(self, mid: str) -> None:
        self.db.execute("DELETE FROM memory_fts WHERE memory_id=?", (mid,))
        self.db.execute("DELETE FROM memory WHERE id=?", (mid,))

    def clear(self) -> None:
        self.db.execute("DELETE FROM memory_fts")
        self.db.execute("DELETE FROM memory")

    def relevant(self, text: str, limit: int = 12) -> list[dict]:
        """Инструкции и предпочтения — всегда; остальное — по релевантности запросу."""
        always = self.db.query("SELECT * FROM memory WHERE status='active' AND category IN ('instruction','preference') "
                               "ORDER BY updated_at DESC LIMIT ?", (limit,))
        ids = {r["id"] for r in always}
        rel = [r for r in self.list(text) if r["id"] not in ids] if text else []
        return (always + rel)[:limit]

    def prompt_block(self, text: str, limit: int = 12) -> str:
        items = self.relevant(text, limit)
        if not items:
            return ""
        lines = [f"- [{CATEGORIES.get(i['category'], i['category'])}] {i['content']}" for i in items]
        return "Сведения о пользователе из долговременной памяти (сохранены с его разрешения):\n" + "\n".join(lines)

    @staticmethod
    def explicit_request(user_text: str) -> str | None:
        m = EXPLICIT.match(user_text or "")
        return m.group(3).strip() if m else None

    @staticmethod
    def extraction_prompt(user_text: str, answer: str) -> list[dict]:
        return [
            {"role": "system", "content": (
                "Ты извлекаешь из диалога долговременно полезные факты о пользователе: предпочтения, проекты, "
                "инструкции, технические параметры, принятые решения. Не извлекай временное и очевидное, не "
                "извлекай чувствительные данные (пароли, номера документов, здоровье). Ответь ТОЛЬКО JSON-массивом "
                "вида [{\"category\": \"preference|project|instruction|technical|decision|fact\", \"content\": \"...\"}]. "
                "Если нечего запоминать — []")},
            {"role": "user", "content": f"Пользователь: {user_text[:3000]}\n\nАссистент: {answer[:1500]}"},
        ]

    @staticmethod
    def parse_extraction(text: str) -> list[dict]:
        m = re.search(r"\[.*\]", text or "", re.S)
        if not m:
            return []
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return []
        out = []
        for d in data if isinstance(data, list) else []:
            if isinstance(d, dict) and isinstance(d.get("content"), str) and 3 < len(d["content"]) < 500:
                out.append({"category": d.get("category", "fact"), "content": d["content"].strip()})
        return out[:5]
