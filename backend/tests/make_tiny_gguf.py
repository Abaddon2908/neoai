"""Создаёт крошечную GGUF-модель (архитектура llama, случайные веса) для интеграционных тестов.

Токенизатор берётся из словаря ggml-vocab-llama-bpe.gguf из исходников llama.cpp.
Модель выдаёт бессмысленный текст — она нужна только для проверки конвейера (загрузка,
потоковая генерация, API), а не качества ответов.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from gguf import GGUFReader, GGUFWriter

LLAMA3_TEMPLATE = (
    "{{- bos_token }}{%- for message in messages %}"
    "{{- '<|start_header_id|>' + message['role'] + '<|end_header_id|>\n\n' }}"
    "{%- if message['content'] is string %}{{- message['content'] }}"
    "{%- else %}{%- for c in message['content'] %}{%- if c['type'] == 'text' %}{{- c['text'] }}{%- endif %}{%- endfor %}{%- endif %}"
    "{{- '<|eot_id|>' }}{%- endfor %}"
    "{%- if add_generation_prompt %}{{- '<|start_header_id|>assistant<|end_header_id|>\n\n' }}{%- endif %}"
)


def field_value(reader: GGUFReader, key: str):
    f = reader.fields.get(key)
    if f is None:
        return None
    return f.contents()


def make(vocab_path: Path, out: Path, n_embd: int = 64, n_layers: int = 2, n_head: int = 4, n_head_kv: int = 2,
         n_ff: int = 128, ctx: int = 2048, embedding: bool = False) -> Path:
    r = GGUFReader(str(vocab_path))
    tokens = field_value(r, "tokenizer.ggml.tokens")
    types = field_value(r, "tokenizer.ggml.token_type")
    merges = field_value(r, "tokenizer.ggml.merges")
    n_vocab = len(tokens)
    rng = np.random.default_rng(42)
    w = GGUFWriter(str(out), "llama")
    w.add_name("NeoAI Tiny Test" + (" Embed" if embedding else ""))
    w.add_context_length(ctx)
    w.add_embedding_length(n_embd)
    w.add_block_count(n_layers)
    w.add_feed_forward_length(n_ff)
    w.add_head_count(n_head)
    w.add_head_count_kv(n_head_kv)
    w.add_layer_norm_rms_eps(1e-5)
    w.add_rope_dimension_count(n_embd // n_head)
    w.add_file_type(1)  # F16
    w.add_tokenizer_model("gpt2")
    w.add_tokenizer_pre("llama-bpe")
    w.add_token_list(tokens)
    w.add_token_types(types)
    w.add_token_merges(merges)
    w.add_bos_token_id(128000)
    w.add_eos_token_id(128009)
    w.add_add_bos_token(True)
    if embedding:
        from gguf.constants import PoolingType
        w.add_pooling_type(PoolingType.MEAN)
    else:
        w.add_chat_template(LLAMA3_TEMPLATE)

    def t(name: str, *shape: int, scale: float = 0.02, ones: bool = False):
        a = np.ones(shape, dtype=np.float32) if ones else (rng.standard_normal(shape) * scale).astype(np.float32)
        w.add_tensor(name, a if len(shape) == 1 else a.astype(np.float16))

    head_dim = n_embd // n_head
    t("token_embd.weight", n_vocab, n_embd)
    for i in range(n_layers):
        t(f"blk.{i}.attn_norm.weight", n_embd, ones=True)
        t(f"blk.{i}.attn_q.weight", n_embd, n_embd)
        t(f"blk.{i}.attn_k.weight", n_head_kv * head_dim, n_embd)
        t(f"blk.{i}.attn_v.weight", n_head_kv * head_dim, n_embd)
        t(f"blk.{i}.attn_output.weight", n_embd, n_embd)
        t(f"blk.{i}.ffn_norm.weight", n_embd, ones=True)
        t(f"blk.{i}.ffn_gate.weight", n_ff, n_embd)
        t(f"blk.{i}.ffn_up.weight", n_ff, n_embd)
        t(f"blk.{i}.ffn_down.weight", n_embd, n_ff)
    t("output_norm.weight", n_embd, ones=True)
    if not embedding:
        t("output.weight", n_vocab, n_embd)
    w.write_header_to_file()
    w.write_kv_data_to_file()
    w.write_tensors_to_file()
    w.close()
    return out


if __name__ == "__main__":
    make(Path(sys.argv[1]), Path(sys.argv[2]), embedding=len(sys.argv) > 3 and sys.argv[3] == "embed")
    print("ok", sys.argv[2])
