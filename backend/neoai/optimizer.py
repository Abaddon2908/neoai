"""Автоматическая оптимизация параметров запуска под оборудование и профиль производительности.

Ключевые сценарии: 6 GB (RTX 2060, Turing) и 8 GB (RTX 5060 Ti, Blackwell), но логика общая
и опирается только на фактические показатели оборудования.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

PROFILES = ("auto", "eco", "performance", "custom")

KV_BYTES = {"f16": 2.0, "q8_0": 34 / 32, "q4_0": 18 / 32}
WINDOWS_DESKTOP_RESERVE_MB = 450  # рабочий стол / браузер обычно держат часть VRAM


@dataclass
class LlamaParams:
    device: str = "auto"           # cpu | gpu:N | auto
    gpu_index: int | None = None
    n_gpu_layers: int = 0
    n_layers_total: int = 0
    ctx_size: int = 4096
    batch_size: int = 512
    ubatch_size: int = 512
    threads: int | None = None
    kv_cache_type: str = "f16"
    flash_attn: str = "auto"       # on | off | auto
    mlock: bool = False
    mmap: bool = True
    parallel: int = 1
    est_vram_mb: int = 0
    est_ram_mb: int = 0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class HwView:
    """Срез оборудования, нужный оптимизатору."""
    gpus: list[dict]
    ram_total_mb: int
    ram_available_mb: int
    cpu_physical: int
    cpu_logical: int

    @classmethod
    def from_snapshot(cls, snap: dict) -> "HwView":
        st = snap.get("static", {})
        return cls(
            gpus=snap.get("gpus", []),
            ram_total_mb=snap.get("ram_total_mb") or st.get("ram_total_mb") or 8192,
            ram_available_mb=snap.get("ram_available_mb") or 4096,
            cpu_physical=st.get("cpu_cores_physical") or 4,
            cpu_logical=st.get("cpu_cores_logical") or 4,
        )


def pick_gpu(hw: HwView, device: str) -> dict | None:
    if not hw.gpus or device == "cpu":
        return None
    if device.startswith("gpu:"):
        try:
            idx = int(device.split(":", 1)[1])
        except ValueError:
            idx = 0
        for g in hw.gpus:
            if g.get("index") == idx:
                return g
        return None
    # auto / hybrid: GPU с наибольшей свободной памятью
    return max(hw.gpus, key=lambda g: (g.get("vram_free_mb") or g.get("vram_total_mb") or 0))


def kv_cache_mb(meta: dict, ctx: int, kv_type: str) -> float:
    n_layers = meta.get("n_layers") or 32
    n_head_kv = meta.get("n_head_kv") or 8
    k_len = meta.get("key_length") or 128
    v_len = meta.get("value_length") or k_len
    per_tok = n_layers * n_head_kv * (k_len + v_len) * KV_BYTES.get(kv_type, 2.0)
    return per_tok * ctx / 2**20


def compute_buffer_mb(meta: dict, ubatch: int) -> float:
    vocab = meta.get("vocab_size") or 128000
    n_embd = meta.get("n_embd") or 4096
    return 180 + vocab * 4 * min(ubatch, 512) / 2**20 * 0.5 + n_embd * ubatch * 4 * 6 / 2**20


def vram_budget_mb(gpu: dict | None, profile: str, custom_limit: int | None) -> int:
    if not gpu:
        return 0
    total = gpu.get("vram_total_mb") or 0
    free = gpu.get("vram_free_mb")
    if free is None:
        free = total - WINDOWS_DESKTOP_RESERVE_MB
    if profile == "eco":
        budget = min(free - 300, int(total * 0.5))
    elif profile == "performance":
        budget = free - 250
    else:
        budget = free - 400
    if custom_limit:
        budget = min(budget, int(custom_limit))
    return max(0, int(budget))


def optimize_llm(meta: dict, hw: HwView, profile: str = "auto", custom: dict | None = None,
                 device: str = "auto", want_ctx: int | None = None) -> LlamaParams:
    custom = custom or {}
    if profile == "custom":
        device = custom.get("device") or device
    p = LlamaParams(device=device)
    n_layers = int(meta.get("n_layers") or 32)
    p.n_layers_total = n_layers
    size_mb = (meta.get("size_bytes") or 0) / 2**20
    ctx_train = int(meta.get("n_ctx_train") or 8192) or 8192

    # потоки CPU
    phys = max(1, hw.cpu_physical)
    if profile == "eco":
        p.threads = max(1, phys // 2)
    elif profile == "custom" and custom.get("cpu_threads"):
        p.threads = int(custom["cpu_threads"])
    else:
        p.threads = phys

    # желаемый контекст
    if profile == "custom":
        ctx = int(custom.get("context_size") or 8192)
    elif want_ctx:
        ctx = want_ctx
    else:
        ctx = {"eco": 4096, "performance": 16384}.get(profile, 8192)
    ctx = max(512, min(ctx, ctx_train))
    p.batch_size = int(custom.get("batch_size") or 512) if profile == "custom" else (256 if profile == "eco" else 512)
    p.ubatch_size = min(p.batch_size, 512)
    p.mmap = bool(custom.get("use_mmap", True)) if profile == "custom" else True
    p.mlock = bool(custom.get("mlock", False)) if profile == "custom" else False
    if profile == "custom":
        p.kv_cache_type = custom.get("kv_cache_type") or "f16"
        p.flash_attn = custom.get("flash_attention") or "auto"

    gpu = pick_gpu(hw, device)
    if gpu is None:
        p.device = "cpu"
        p.n_gpu_layers = 0
        p.ctx_size = ctx
        p.est_ram_mb = int(size_mb + kv_cache_mb(meta, ctx, p.kv_cache_type) + compute_buffer_mb(meta, p.ubatch_size))
        p.notes.append("Вычисления на процессоре" + (" (видеокарта NVIDIA не найдена)" if not hw.gpus else ""))
        _ram_check(p, hw)
        return p

    p.gpu_index = gpu.get("index", 0)
    p.device = f"gpu:{p.gpu_index}"
    budget = vram_budget_mb(gpu, profile, custom.get("vram_limit_mb") if profile == "custom" else None)
    cc = gpu.get("compute_capability")
    if p.flash_attn == "auto" and cc:
        try:
            p.flash_attn = "on" if float(cc) >= 7.5 else "off"
        except ValueError:
            pass

    per_layer = size_mb * 0.94 / n_layers
    head_mb = size_mb * 0.06

    def need(layers: int, c: int, kvt: str) -> float:
        frac = layers / n_layers
        offload_head = layers >= n_layers
        return (per_layer * layers + (head_mb if offload_head else 0)
                + kv_cache_mb(meta, c, kvt) * frac + compute_buffer_mb(meta, p.ubatch_size))

    # пользовательское число слоёв
    if profile == "custom" and custom.get("gpu_layers") is not None:
        gl = int(custom["gpu_layers"])
        p.n_gpu_layers = n_layers + 1 if gl < 0 else min(gl, n_layers + 1)
        p.ctx_size = ctx
        p.est_vram_mb = int(need(min(p.n_gpu_layers, n_layers), ctx, p.kv_cache_type))
        if p.est_vram_mb > budget:
            p.notes.append("Внимание: выбранные параметры могут не поместиться в видеопамять")
        p.est_ram_mb = int(max(0, size_mb - per_layer * min(p.n_gpu_layers, n_layers)))
        return p

    kv_options = [p.kv_cache_type] if profile == "custom" else ["f16", "q8_0"]
    ctx_options = sorted({ctx, min(ctx, 8192), min(ctx, 4096), min(ctx, 2048)}, reverse=True)
    # 1) пытаемся уместить модель целиком
    for c in ctx_options:
        for kvt in kv_options:
            if kvt != "f16" and p.flash_attn == "off":
                continue  # квантованный V-кэш требует flash attention
            if need(n_layers, c, kvt) <= budget:
                p.n_gpu_layers = n_layers + 1
                p.ctx_size, p.kv_cache_type = c, kvt
                p.est_vram_mb = int(need(n_layers, c, kvt))
                if c < ctx:
                    p.notes.append(f"Контекст уменьшен до {c} токенов, чтобы модель целиком поместилась в VRAM")
                if kvt != "f16":
                    p.notes.append("KV-кэш квантован в Q8_0 для экономии видеопамяти")
                p.notes.append("Модель полностью на видеокарте")
                _ram_check(p, hw)
                return p
    # 2) частичная выгрузка в оперативную память
    c = min(ctx, 8192) if profile != "eco" else min(ctx, 4096)
    kvt = "q8_0" if p.flash_attn != "off" and profile != "custom" else p.kv_cache_type
    layers = n_layers
    while layers > 0 and need(layers, c, kvt) > budget:
        layers -= 1
    p.n_gpu_layers = layers
    p.ctx_size, p.kv_cache_type = c, kvt
    p.est_vram_mb = int(need(layers, c, kvt)) if layers else 0
    p.est_ram_mb = int(per_layer * (n_layers - layers) + head_mb + kv_cache_mb(meta, c, kvt) * (n_layers - layers) / n_layers)
    if layers == 0:
        p.notes.append("Видеопамяти недостаточно — модель работает на CPU")
    else:
        p.notes.append(f"Частичная выгрузка: {layers}/{n_layers} слоёв на GPU, остальное в оперативной памяти")
    _ram_check(p, hw)
    return p


def _ram_check(p: LlamaParams, hw: HwView) -> None:
    if p.est_ram_mb > hw.ram_available_mb * 0.9:
        p.notes.append("Внимание: модели может не хватить оперативной памяти — выберите меньшее квантование")


def reduce_after_oom(p: LlamaParams) -> LlamaParams | None:
    """Снижает требования после ошибки нехватки видеопамяти. None — снижать больше нечего."""
    q = LlamaParams(**{**p.to_dict(), "notes": list(p.notes)})
    if q.ubatch_size > 256:
        q.ubatch_size = q.batch_size = 256
        q.notes.append("OOM: уменьшен размер пакета до 256")
        return q
    if q.ctx_size > 4096:
        q.ctx_size = 4096
        q.notes.append("OOM: контекст уменьшен до 4096")
        return q
    if q.kv_cache_type == "f16" and q.flash_attn != "off":
        q.kv_cache_type = "q8_0"
        q.notes.append("OOM: KV-кэш квантован в Q8_0")
        return q
    if q.n_gpu_layers > 0:
        layers = min(q.n_gpu_layers, q.n_layers_total)
        q.n_gpu_layers = max(0, int(math.floor(layers * 0.75)) - 1)
        q.notes.append(f"OOM: на GPU оставлено {q.n_gpu_layers} слоёв")
        return q
    if q.ctx_size > 2048:
        q.ctx_size = 2048
        q.notes.append("OOM: контекст уменьшен до 2048")
        return q
    return None


# ----------------------------------------------------------------- изображения
FAMILY_DEFAULT_RES = {"sd15": 512, "sd2": 768, "sdxl": 1024, "flux": 1024, "sd3": 1024}


def optimize_image(family: str, hw: HwView, profile: str = "auto", device: str = "auto") -> dict:
    gpu = pick_gpu(hw, device)
    total = (gpu or {}).get("vram_total_mb") or 0
    res = FAMILY_DEFAULT_RES.get(family, 768)
    out: dict[str, Any] = {"comfy_args": [], "max_batch": 1, "base_resolution": res, "notes": [],
                           "device": f"gpu:{gpu['index']}" if gpu else "cpu", "vae_tiled": False}
    if gpu is None:
        out["comfy_args"] = ["--cpu"]
        out["notes"].append("Генерация на CPU будет очень медленной")
        out["base_resolution"] = min(res, 512)
        return out
    out["comfy_args"] += ["--cuda-device", str(gpu["index"])]
    heavy = family in ("flux", "sd3")
    if total <= 6500:
        if heavy or family == "sdxl":
            out["comfy_args"].append("--lowvram")
            out["vae_tiled"] = True
            out["notes"].append("6 GB VRAM: включён режим lowvram и тайловый VAE")
        else:
            out["comfy_args"].append("--normalvram")
            out["max_batch"] = 2
        if heavy and profile != "performance":
            out["base_resolution"] = 768
    elif total <= 9000:
        if heavy:
            out["comfy_args"].append("--lowvram")
            out["notes"].append("8 GB VRAM: FLUX/SD3 работают с частичной выгрузкой в RAM")
        else:
            out["comfy_args"].append("--normalvram")
        out["max_batch"] = 4 if family == "sd15" else 2
        if family == "sdxl":
            out["vae_tiled"] = profile == "eco"
    else:
        out["comfy_args"].append("--highvram" if profile == "performance" else "--normalvram")
        out["max_batch"] = 4
    if profile == "eco":
        out["max_batch"] = 1
        if "--lowvram" not in out["comfy_args"]:
            out["comfy_args"] = [a for a in out["comfy_args"] if a not in ("--normalvram", "--highvram")] + ["--lowvram"]
    out["comfy_args"].append("--preview-method")
    out["comfy_args"].append("auto")
    return out


def recommend_tier(hw: HwView) -> dict:
    """Рекомендации для мастера первого запуска."""
    gpu = pick_gpu(hw, "auto")
    vram = (gpu or {}).get("vram_total_mb") or 0
    ram = hw.ram_total_mb
    if vram >= 11000:
        tier = "high"
    elif vram >= 7500:
        tier = "8gb"
    elif vram >= 5500:
        tier = "6gb"
    elif vram > 0:
        tier = "4gb"
    else:
        tier = "cpu"
    return {"tier": tier, "vram_mb": vram, "ram_mb": ram, "gpu": gpu}
