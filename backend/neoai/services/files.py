"""Работа с файлами: извлечение текста (PDF, DOCX, XLSX, CSV, JSON, YAML, XML, ZIP, код, логи…)
и локальный поиск по содержимому (RAG: FTS5 + векторные эмбеддинги в SQLite)."""
from __future__ import annotations

import csv
import io
import json
import mimetypes
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

from ..db import Database, fts_query, new_id

CODE_EXT = {
    ".py", ".java", ".kt", ".kts", ".js", ".jsx", ".ts", ".tsx", ".php", ".html", ".htm", ".css", ".scss", ".sql",
    ".cs", ".c", ".h", ".cpp", ".hpp", ".go", ".rs", ".rb", ".lua", ".sh", ".bat", ".ps1", ".gradle", ".groovy",
    ".properties", ".toml", ".ini", ".cfg", ".vue", ".svelte", ".swift", ".dart", ".r", ".m", ".mcmeta",
}
TEXT_EXT = {".txt", ".md", ".markdown", ".log", ".rst", ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml", ".env.example"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
MAX_FILE_MB = 512
MAX_ZIP_MEMBERS = 2000
MAX_ZIP_UNCOMPRESSED = 400 * 2**20
CHUNK_CHARS = 1400
CHUNK_OVERLAP = 200
INLINE_LIMIT_CHARS = 24000  # меньше — документ можно передать целиком


def kind_of(name: str) -> str:
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        return "pdf"
    if ext == ".docx":
        return "docx"
    if ext in (".xlsx", ".xlsm"):
        return "xlsx"
    if ext == ".zip" or ext == ".jar":
        return "zip"
    if ext in IMAGE_EXT:
        return "image"
    if ext in CODE_EXT:
        return "code"
    if ext in TEXT_EXT or ext == "":
        return "text"
    return "binary"


def _decode(b: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251", "latin-1"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", errors="replace")


def extract_text(path: Path, name: str | None = None) -> tuple[str, list[dict]]:
    """Возвращает (текст, сегменты [{text, location}])."""
    name = name or path.name
    k = kind_of(name)
    ext = Path(name).suffix.lower()
    if k == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        segs = []
        for i, page in enumerate(reader.pages):
            t = (page.extract_text() or "").strip()
            if t:
                segs.append({"text": t, "location": f"стр. {i + 1}"})
        return "\n\n".join(s["text"] for s in segs), segs
    if k == "docx":
        import docx  # python-docx

        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs if p.text.strip()]
        for ti, table in enumerate(d.tables):
            for row in table.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        text = "\n".join(parts)
        return text, [{"text": text, "location": None}]
    if k == "xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(str(path), read_only=True, data_only=True)
        segs = []
        for ws in wb.worksheets:
            rows = []
            for r_i, row in enumerate(ws.iter_rows(values_only=True)):
                if r_i > 20000:
                    rows.append("… (строки обрезаны)")
                    break
                if any(v is not None for v in row):
                    rows.append(" | ".join("" if v is None else str(v) for v in row))
            if rows:
                segs.append({"text": f"Лист «{ws.title}»:\n" + "\n".join(rows), "location": f"лист {ws.title}"})
        return "\n\n".join(s["text"] for s in segs), segs
    if k == "zip":
        return _extract_zip(path)
    if k == "image":
        from PIL import Image

        with Image.open(path) as im:
            info = f"Изображение {im.width}×{im.height}, режим {im.mode}, формат {im.format}"
        return info, [{"text": info, "location": None}]
    if k == "binary":
        raise ValueError(f"Формат {ext or name} не поддерживается для анализа текста")
    raw = path.read_bytes()
    text = _decode(raw)
    if ext == ".json":
        try:
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=1)
        except json.JSONDecodeError:
            pass
    elif ext in (".csv", ".tsv"):
        try:
            dialect = csv.Sniffer().sniff(text[:5000]) if ext == ".csv" else csv.excel_tab
            rows = list(csv.reader(io.StringIO(text), dialect))
            text = "\n".join(" | ".join(r) for r in rows)
        except csv.Error:
            pass
    return text, [{"text": text, "location": None}]


def _extract_zip(path: Path) -> tuple[str, list[dict]]:
    segs = []
    listing = []
    total = 0
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if len(infos) > MAX_ZIP_MEMBERS * 5:
            raise ValueError("Архив содержит слишком много файлов")
        for info in infos[:MAX_ZIP_MEMBERS]:
            listing.append(f"{info.filename} ({info.file_size} Б)")
            if info.is_dir() or info.file_size > 5 * 2**20:
                continue
            k = kind_of(info.filename)
            if k not in ("code", "text"):
                continue
            total += info.file_size
            if total > MAX_ZIP_UNCOMPRESSED:  # защита от zip-бомб
                break
            # архив только читается в память — ничего не распаковывается и не исполняется
            segs.append({"text": _decode(z.read(info)), "location": info.filename})
    head = "Содержимое архива:\n" + "\n".join(listing[:500])
    return head + "\n\n" + "\n\n".join(f"--- {s['location']} ---\n{s['text']}" for s in segs), \
        [{"text": head, "location": "оглавление"}] + segs


def chunk_segments(segs: list[dict], size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[dict]:
    chunks = []
    for s in segs:
        text = re.sub(r"[ \t]+", " ", s["text"]).strip()
        if not text:
            continue
        start = 0
        while start < len(text):
            end = min(len(text), start + size)
            if end < len(text):
                cut = max(text.rfind("\n\n", start, end), text.rfind(". ", start, end), text.rfind("\n", start, end))
                if cut > start + size // 2:
                    end = cut + 1
            chunks.append({"text": text[start:end].strip(), "location": s.get("location")})
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
    return [c for c in chunks if c["text"]]


class DocumentStore:
    def __init__(self, db: Database, uploads_dir: Path):
        self.db = db
        self.uploads = uploads_dir

    def save_upload(self, filename: str, data: bytes) -> Path:
        if len(data) > MAX_FILE_MB * 2**20:
            raise ValueError(f"Файл больше {MAX_FILE_MB} МБ")
        safe = re.sub(r"[^\w.\-() ]+", "_", Path(filename).name)[:150] or "file"
        d = self.uploads / time.strftime("%Y-%m")
        d.mkdir(parents=True, exist_ok=True)
        dest = d / f"{new_id()[:8]}_{safe}"
        dest.write_bytes(data)
        return dest

    def ingest(self, path: Path, name: str) -> dict:
        text, segs = extract_text(path, name)
        chunks = chunk_segments(segs)
        did = new_id()
        mime = mimetypes.guess_type(name)[0]
        self.db.execute(
            "INSERT INTO documents(id,name,path,mime,size,kind,chars,chunks,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (did, name, str(path), mime, path.stat().st_size, kind_of(name), len(text), len(chunks), time.time()))
        for i, c in enumerate(chunks):
            cur = self.db.execute("INSERT INTO chunks(doc_id,idx,text,location) VALUES(?,?,?,?)",
                                  (did, i, c["text"], c["location"]))
            self.db.execute("INSERT INTO chunks_fts(text,chunk_id,doc_id) VALUES(?,?,?)", (c["text"], cur.lastrowid, did))
        return self.get(did)  # type: ignore[return-value]

    async def embed_document(self, doc_id: str, embed_fn) -> bool:
        rows = self.db.query("SELECT id, text FROM chunks WHERE doc_id=? AND embedding IS NULL ORDER BY idx", (doc_id,))
        if not rows:
            return True
        vecs = await embed_fn([r["text"] for r in rows])
        if vecs is None:
            return False
        for r, v in zip(rows, vecs):
            a = np.asarray(v, dtype=np.float32)
            a /= (np.linalg.norm(a) or 1.0)
            self.db.execute("UPDATE chunks SET embedding=? WHERE id=?", (a.tobytes(), r["id"]))
        self.db.execute("UPDATE documents SET embedded=1 WHERE id=?", (doc_id,))
        return True

    def get(self, doc_id: str) -> dict | None:
        return self.db.one("SELECT * FROM documents WHERE id=?", (doc_id,))

    def list(self) -> list[dict]:
        return self.db.query("SELECT * FROM documents ORDER BY created_at DESC")

    def delete(self, doc_id: str) -> None:
        d = self.get(doc_id)
        self.db.execute("DELETE FROM chunks_fts WHERE doc_id=?", (doc_id,))
        self.db.execute("DELETE FROM documents WHERE id=?", (doc_id,))
        if d:
            p = Path(d["path"])
            if p.exists() and self.uploads.resolve() in p.resolve().parents:
                p.unlink()

    def full_text(self, doc_id: str) -> str:
        return "\n".join(r["text"] for r in self.db.query("SELECT text FROM chunks WHERE doc_id=? ORDER BY idx", (doc_id,)))

    async def search(self, query: str, doc_ids: list[str] | None = None, k: int = 8, embed_fn=None) -> list[dict]:
        """Гибридный поиск: полнотекстовый (BM25) + косинусная близость эмбеддингов (если доступны)."""
        scores: dict[int, float] = {}
        q = fts_query(query)
        filt = ""
        params: list[Any] = []
        if doc_ids:
            filt = f" AND doc_id IN ({','.join('?' * len(doc_ids))})"
            params = list(doc_ids)
        if q:
            rows = self.db.query(f"SELECT chunk_id, bm25(chunks_fts) AS s FROM chunks_fts WHERE chunks_fts MATCH ?{filt} "
                                 f"ORDER BY s LIMIT 50", [q, *params])
            for rank, r in enumerate(rows):
                scores[int(r["chunk_id"])] = scores.get(int(r["chunk_id"]), 0) + 1.0 / (rank + 10)
        if embed_fn is not None:
            emb_rows = self.db.query(f"SELECT id, embedding FROM chunks WHERE embedding IS NOT NULL"
                                     f"{filt.replace('doc_id', 'doc_id')}", params)
            if emb_rows:
                qv = await embed_fn([query])
                if qv:
                    qa = np.asarray(qv[0], dtype=np.float32)
                    qa /= (np.linalg.norm(qa) or 1.0)
                    mat = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in emb_rows])
                    sims = mat @ qa
                    order = np.argsort(-sims)[:50]
                    for rank, i in enumerate(order):
                        cid = int(emb_rows[int(i)]["id"])
                        scores[cid] = scores.get(cid, 0) + 1.0 / (rank + 10)
        top = sorted(scores.items(), key=lambda kv: -kv[1])[:k]
        out = []
        for cid, s in top:
            r = self.db.one("SELECT c.id, c.text, c.location, c.doc_id, d.name FROM chunks c JOIN documents d "
                            "ON d.id=c.doc_id WHERE c.id=?", (cid,))
            if r:
                out.append({**r, "score": round(s, 4)})
        return out

    async def context_for(self, doc_ids: list[str], query: str, embed_fn=None, budget_chars: int = INLINE_LIMIT_CHARS) -> str:
        """Небольшие документы — целиком, большие — только релевантные фрагменты (RAG)."""
        parts = []
        big = []
        for did in doc_ids:
            d = self.get(did)
            if not d:
                continue
            if d["chars"] <= budget_chars // max(1, len(doc_ids)):
                parts.append(f"<document name=\"{d['name']}\">\n{self.full_text(did)}\n</document>")
            else:
                big.append(did)
        if big:
            hits = await self.search(query, big, k=10, embed_fn=embed_fn)
            for h in hits:
                loc = f", {h['location']}" if h.get("location") else ""
                parts.append(f"<fragment source=\"{h['name']}{loc}\">\n{h['text']}\n</fragment>")
        return "\n\n".join(parts)


def copy_into(src: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    shutil.copy2(src, dest)
    return dest
