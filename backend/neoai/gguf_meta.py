"""Минимальный читатель метаданных GGUF (только заголовок, без загрузки весов)."""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, BinaryIO

_SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}


class GGUFError(ValueError):
    pass


def _read(f: BinaryIO, fmt: str) -> Any:
    size = struct.calcsize(fmt)
    data = f.read(size)
    if len(data) != size:
        raise GGUFError("Файл GGUF обрезан")
    return struct.unpack(fmt, data)[0]


def _read_str(f: BinaryIO) -> str:
    n = _read(f, "<Q")
    if n > 1 << 24:
        raise GGUFError("Некорректная длина строки в GGUF")
    return f.read(n).decode("utf-8", errors="replace")


def _read_value(f: BinaryIO, t: int, keep_arrays: bool) -> Any:
    if t in _SCALARS:
        return _read(f, _SCALARS[t])
    if t == 8:
        return _read_str(f)
    if t == 9:
        it = _read(f, "<I")
        n = _read(f, "<Q")
        if it in _SCALARS and not keep_arrays:
            f.seek(struct.calcsize(_SCALARS[it]) * n, 1)
            return {"array_len": n}
        items = []
        for _ in range(n):
            v = _read_value(f, it, keep_arrays)
            if keep_arrays:
                items.append(v)
        return items if keep_arrays else {"array_len": n}
    raise GGUFError(f"Неизвестный тип значения GGUF: {t}")


def read_metadata(path: str | Path, keep_arrays: bool = False) -> dict:
    p = Path(path)
    with p.open("rb") as raw:
        import io

        f = io.BufferedReader(raw, buffer_size=1 << 20)
        if f.read(4) != b"GGUF":
            raise GGUFError("Это не файл GGUF")
        version = _read(f, "<I")
        if version not in (2, 3):
            raise GGUFError(f"Неподдерживаемая версия GGUF: {version}")
        n_tensors = _read(f, "<Q")
        n_kv = _read(f, "<Q")
        kv: dict[str, Any] = {}
        for _ in range(n_kv):
            key = _read_str(f)
            t = _read(f, "<I")
            kv[key] = _read_value(f, t, keep_arrays)
    kv["__version__"] = version
    kv["__tensor_count__"] = n_tensors
    return kv


FILE_TYPES = {
    0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 7: "Q8_0", 8: "Q5_0", 9: "Q5_1", 10: "Q2_K", 11: "Q3_K_S",
    12: "Q3_K_M", 13: "Q3_K_L", 14: "Q4_K_S", 15: "Q4_K_M", 16: "Q5_K_S", 17: "Q5_K_M", 18: "Q6_K",
    19: "IQ2_XXS", 20: "IQ2_XS", 21: "Q2_K_S", 22: "IQ3_XS", 23: "IQ3_XXS", 24: "IQ1_S", 25: "IQ4_NL",
    26: "IQ3_S", 27: "IQ3_M", 28: "IQ2_S", 29: "IQ2_M", 30: "IQ4_XS", 31: "IQ1_M", 32: "BF16",
    36: "TQ1_0", 37: "TQ2_0", 38: "MXFP4",
}


def summarize(path: str | Path) -> dict:
    """Ключевые параметры модели для оптимизатора."""
    p = Path(path)
    kv = read_metadata(p)
    arch = kv.get("general.architecture", "llama")

    def g(name: str, default: Any = None) -> Any:
        return kv.get(f"{arch}.{name}", default)

    n_head = g("attention.head_count") or 0
    if isinstance(n_head, dict):  # массив по слоям
        n_head = 0
    n_head_kv = g("attention.head_count_kv", n_head)
    if isinstance(n_head_kv, dict):
        n_head_kv = n_head
    n_embd = g("embedding_length") or 0
    key_len = g("attention.key_length") or (n_embd // n_head if n_head else 128)
    val_len = g("attention.value_length") or key_len
    size = p.stat().st_size
    # учёт многофайловых моделей (*-00001-of-0000N.gguf)
    import re

    m = re.search(r"-(\d{5})-of-(\d{5})\.gguf$", p.name)
    if m:
        total = 0
        for sib in p.parent.glob(p.name[: m.start()] + "-*-of-" + m.group(2) + ".gguf"):
            total += sib.stat().st_size
        size = total or size
    ft = kv.get("general.file_type")
    return {
        "architecture": arch,
        "name": kv.get("general.name") or p.stem,
        "n_layers": int(g("block_count") or 0),
        "n_ctx_train": int(g("context_length") or 0),
        "n_embd": int(n_embd),
        "n_head": int(n_head),
        "n_head_kv": int(n_head_kv or n_head or 0),
        "key_length": int(key_len),
        "value_length": int(val_len),
        "expert_count": int(g("expert_count") or 0),
        "file_type": FILE_TYPES.get(ft, str(ft) if ft is not None else None),
        "size_bytes": size,
        "vocab_size": int(kv.get("tokenizer.ggml.tokens", {}).get("array_len", 0)) if isinstance(
            kv.get("tokenizer.ggml.tokens"), dict) else 0,
        "has_chat_template": "tokenizer.chat_template" in kv,
        "pooling": g("pooling_type"),
        "is_mmproj": arch == "clip" or "clip.has_vision_encoder" in kv,
    }
