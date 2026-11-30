"""Встроенный каталог моделей.

Файлы не прописаны жёстко: для каждой модели указан репозиторий и шаблон имени файла.
Реальные имена, размеры и SHA-256 запрашиваются у Hugging Face при скачивании.
Размеры в каталоге — ориентировочные (помечаются «≈» в интерфейсе) до получения данных от источника.
"""
from __future__ import annotations

from typing import Any

CATEGORIES = {
    "universal": "Универсальные",
    "code": "Программирование",
    "reasoning": "Рассуждение",
    "vision": "Анализ изображений",
    "image": "Генерация изображений",
    "voice": "Голосовые модели",
    "compact": "Компактные",
    "performance": "Производительные",
    "service": "Служебные",
}


def _llm(id_, name, repo, pattern, params, size_mb, ctx, cats, desc, license_, langs, purpose,
         kind="llm", mmproj=None, version="", quant="Q4_K_M", tags=None):
    src: dict[str, Any] = {"type": "hf", "repo": repo, "include": [pattern]}
    if mmproj:
        src["mmproj"] = mmproj
    return {
        "id": id_, "name": name, "kind": kind, "format": "GGUF", "quant": quant, "params": params,
        "approx_size_mb": size_mb, "context": ctx, "categories": cats, "description": desc,
        "license": license_, "languages": langs, "purpose": purpose, "version": version,
        "source": src, "tags": tags or [], "engine": "llama.cpp",
        "min_vram_mb": int(size_mb * 1.05 + 700), "rec_ram_mb": int(max(8192, size_mb * 1.6 + 4096)),
    }


RU_EN = ["Русский", "English", "+ многие другие"]

CATALOG: list[dict] = [
    # ---------------------------------------------------------------- универсальные
    _llm("qwen3-8b", "Qwen3 8B", "Qwen/Qwen3-8B-GGUF", "*Q4_K_M*.gguf", "8B", 5000, 32768,
         ["universal", "reasoning", "performance"], "Сильная универсальная модель с режимом рассуждений (thinking), хорошо знает русский.",
         "Apache-2.0", RU_EN, "Диалог, анализ, рассуждения", version="3", tags=["tools", "thinking"]),
    _llm("qwen3-4b", "Qwen3 4B", "Qwen/Qwen3-4B-GGUF", "*Q4_K_M*.gguf", "4B", 2500, 32768,
         ["universal", "compact", "reasoning"], "Компактная универсальная модель — оптимальна для 6 GB VRAM с большим контекстом.",
         "Apache-2.0", RU_EN, "Диалог, рассуждения", version="3", tags=["tools", "thinking"]),
    _llm("qwen2.5-7b", "Qwen2.5 7B Instruct", "bartowski/Qwen2.5-7B-Instruct-GGUF", "*Q4_K_M.gguf", "7.6B", 4680, 32768,
         ["universal"], "Проверенная универсальная модель с хорошим русским языком.",
         "Apache-2.0", RU_EN, "Диалог, тексты, перевод", version="2.5", tags=["tools"]),
    _llm("llama3.1-8b", "Llama 3.1 8B Instruct", "bartowski/Meta-Llama-3.1-8B-Instruct-GGUF", "*Q4_K_M.gguf", "8B", 4920, 131072,
         ["universal"], "Универсальная модель Meta с длинным контекстом.",
         "Llama 3.1 Community License", ["English", "Deutsch", "Français", "Русский (ограниченно)"], "Диалог", version="3.1", tags=["tools"]),
    _llm("llama3.2-3b", "Llama 3.2 3B Instruct", "bartowski/Llama-3.2-3B-Instruct-GGUF", "*Q4_K_M.gguf", "3.2B", 2020, 131072,
         ["universal", "compact"], "Лёгкая модель Meta для слабых систем.",
         "Llama 3.2 Community License", ["English", "+ 7 языков"], "Диалог", version="3.2"),
    _llm("gemma3-4b", "Gemma 3 4B (с анализом изображений)", "ggml-org/gemma-3-4b-it-GGUF", "*Q4_K_M.gguf", "4B", 2490, 131072,
         ["universal", "vision", "compact"], "Мультимодальная модель Google: текст и изображения, 140+ языков.",
         "Gemma Terms of Use", RU_EN, "Диалог, анализ изображений", kind="vision", mmproj="mmproj*.gguf", version="3"),
    _llm("gemma3-12b", "Gemma 3 12B (с анализом изображений)", "ggml-org/gemma-3-12b-it-GGUF", "*Q4_K_M.gguf", "12B", 7300, 131072,
         ["universal", "vision", "performance"], "Крупная мультимодальная модель; на 6–8 GB работает с частичной выгрузкой в RAM.",
         "Gemma Terms of Use", RU_EN, "Диалог, анализ изображений", kind="vision", mmproj="mmproj*.gguf", version="3"),
    _llm("mistral-nemo-12b", "Mistral Nemo 12B Instruct", "bartowski/Mistral-Nemo-Instruct-2407-GGUF", "*Q4_K_M.gguf", "12B", 7480, 131072,
         ["universal", "performance"], "Модель Mistral AI и NVIDIA с хорошей мультиязычностью.",
         "Apache-2.0", RU_EN, "Диалог, тексты", version="2407"),
    _llm("mistral-7b", "Mistral 7B Instruct v0.3", "bartowski/Mistral-7B-Instruct-v0.3-GGUF", "*Q4_K_M.gguf", "7.2B", 4370, 32768,
         ["universal"], "Классическая быстрая модель Mistral.", "Apache-2.0", ["English", "+ европейские языки"], "Диалог", version="0.3"),
    _llm("phi4-mini", "Phi-4 mini Instruct", "bartowski/microsoft_Phi-4-mini-instruct-GGUF", "*Q4_K_M.gguf", "3.8B", 2490, 131072,
         ["universal", "compact", "reasoning"], "Компактная модель Microsoft с сильной логикой и математикой.",
         "MIT", ["English", "+ мультиязычная"], "Рассуждения, математика", version="4"),
    _llm("phi4-14b", "Phi-4 14B", "bartowski/phi-4-GGUF", "*Q4_K_M.gguf", "14.7B", 9050, 16384,
         ["reasoning", "performance"], "Крупная модель Microsoft для логики; на 8 GB — с выгрузкой в RAM.",
         "MIT", ["English"], "Рассуждения", version="4"),
    # ---------------------------------------------------------------- программирование
    _llm("qwen2.5-coder-7b", "Qwen2.5 Coder 7B Instruct", "bartowski/Qwen2.5-Coder-7B-Instruct-GGUF", "*Q4_K_M.gguf", "7.6B", 4680, 32768,
         ["code"], "Специализированная модель для программирования: Java, Python, JS/TS, C#, SQL и др.",
         "Apache-2.0", RU_EN, "Генерация и анализ кода", version="2.5", tags=["tools", "code"]),
    _llm("qwen2.5-coder-3b", "Qwen2.5 Coder 3B Instruct", "bartowski/Qwen2.5-Coder-3B-Instruct-GGUF", "*Q4_K_M.gguf", "3.1B", 1930, 32768,
         ["code", "compact"], "Быстрая модель для кода, подходит для 4–6 GB VRAM.",
         "Qwen Research License", RU_EN, "Код, автодополнение", version="2.5", tags=["code"]),
    _llm("qwen2.5-coder-14b", "Qwen2.5 Coder 14B Instruct", "bartowski/Qwen2.5-Coder-14B-Instruct-GGUF", "*Q4_K_M.gguf", "14.7B", 8990, 32768,
         ["code", "performance"], "Мощная модель для кода; на 8 GB — с частичной выгрузкой в RAM.",
         "Apache-2.0", RU_EN, "Сложные задачи программирования", version="2.5", tags=["tools", "code"]),
    # ---------------------------------------------------------------- рассуждение
    _llm("deepseek-r1-7b", "DeepSeek R1 Distill Qwen 7B", "bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF", "*Q4_K_M.gguf", "7.6B", 4680, 131072,
         ["reasoning"], "Модель рассуждений DeepSeek (цепочка мыслей), дистиллированная в Qwen.",
         "MIT", RU_EN, "Математика, логика", version="R1", tags=["thinking"]),
    _llm("deepseek-r1-14b", "DeepSeek R1 Distill Qwen 14B", "bartowski/DeepSeek-R1-Distill-Qwen-14B-GGUF", "*Q4_K_M.gguf", "14.8B", 8990, 131072,
         ["reasoning", "performance"], "Сильная модель рассуждений; на 8 GB — с выгрузкой в RAM.",
         "MIT", RU_EN, "Сложная логика", version="R1", tags=["thinking"]),
    # ---------------------------------------------------------------- анализ изображений
    _llm("qwen2.5-vl-7b", "Qwen2.5 VL 7B", "ggml-org/Qwen2.5-VL-7B-Instruct-GGUF", "*Q4_K_M.gguf", "8.3B", 4680, 32768,
         ["vision"], "Мультимодальная модель: распознавание текста на фото, анализ скриншотов и документов.",
         "Apache-2.0", RU_EN, "Анализ изображений", kind="vision", mmproj="mmproj*f16*.gguf", version="2.5"),
    _llm("qwen2.5-vl-3b", "Qwen2.5 VL 3B", "ggml-org/Qwen2.5-VL-3B-Instruct-GGUF", "*Q4_K_M.gguf", "3.8B", 1930, 32768,
         ["vision", "compact"], "Компактная мультимодальная модель.",
         "Qwen Research License", RU_EN, "Анализ изображений", kind="vision", mmproj="mmproj*f16*.gguf", version="2.5"),
    # ---------------------------------------------------------------- служебные
    {
        "id": "qwen3-embed-0.6b", "name": "Qwen3 Embedding 0.6B", "kind": "embedding", "format": "GGUF", "quant": "Q8_0",
        "params": "0.6B", "approx_size_mb": 640, "context": 32768, "categories": ["service", "compact"],
        "description": "Модель эмбеддингов для поиска по документам (RAG). Работает на CPU.",
        "license": "Apache-2.0", "languages": RU_EN, "purpose": "Векторный поиск по документам", "version": "3",
        "source": {"type": "hf", "repo": "Qwen/Qwen3-Embedding-0.6B-GGUF", "include": ["*Q8_0.gguf"]},
        "tags": [], "engine": "llama.cpp", "min_vram_mb": 0, "rec_ram_mb": 4096,
    },
    # ---------------------------------------------------------------- генерация изображений
    {
        "id": "sd15", "name": "Stable Diffusion 1.5", "kind": "image", "family": "sd15", "format": "safetensors", "quant": "FP16",
        "params": "0.9B", "approx_size_mb": 2030, "categories": ["image", "compact"],
        "description": "Базовая модель SD 1.5: быстрая, огромная экосистема LoRA. Разрешение 512×512.",
        "license": "CreativeML OpenRAIL-M", "languages": ["English (промпты)"], "purpose": "Генерация изображений", "version": "1.5",
        "source": {"type": "hf", "repo": "stable-diffusion-v1-5/stable-diffusion-v1-5", "include": ["v1-5-pruned-emaonly-fp16.safetensors"]},
        "tags": [], "engine": "ComfyUI", "min_vram_mb": 2500, "rec_ram_mb": 8192,
    },
    {
        "id": "sdxl-base", "name": "Stable Diffusion XL Base 1.0", "kind": "image", "family": "sdxl", "format": "safetensors",
        "quant": "FP16", "params": "3.5B", "approx_size_mb": 6940, "categories": ["image"],
        "description": "SDXL: высокое качество в 1024×1024. На 6 GB работает в режиме lowvram.",
        "license": "CreativeML OpenRAIL++-M", "languages": ["English (промпты)"], "purpose": "Генерация изображений", "version": "1.0",
        "source": {"type": "hf", "repo": "stabilityai/stable-diffusion-xl-base-1.0", "include": ["sd_xl_base_1.0.safetensors"]},
        "tags": [], "engine": "ComfyUI", "min_vram_mb": 5000, "rec_ram_mb": 16384,
    },
    {
        "id": "sdxl-turbo", "name": "SDXL Turbo", "kind": "image", "family": "sdxl", "format": "safetensors", "quant": "FP16",
        "params": "3.5B", "approx_size_mb": 6940, "categories": ["image", "performance"],
        "description": "Генерация за 1–4 шага (512×512). Лицензия только для некоммерческого использования.",
        "license": "SAI Non-Commercial Research Community License", "languages": ["English (промпты)"],
        "purpose": "Быстрая генерация", "version": "1.0", "turbo": True,
        "source": {"type": "hf", "repo": "stabilityai/sdxl-turbo", "include": ["sd_xl_turbo_1.0_fp16.safetensors"]},
        "tags": [], "engine": "ComfyUI", "min_vram_mb": 5000, "rec_ram_mb": 16384,
    },
    {
        "id": "flux-schnell-fp8", "name": "FLUX.1 schnell (FP8)", "kind": "image", "family": "flux", "format": "safetensors",
        "quant": "FP8", "params": "12B", "approx_size_mb": 17200, "categories": ["image", "performance"],
        "description": "FLUX.1 schnell: отличное качество за 4 шага. На 6–8 GB работает с выгрузкой в RAM (нужно 32 GB RAM).",
        "license": "Apache-2.0", "languages": ["English (промпты)"], "purpose": "Генерация изображений", "version": "1",
        "source": {"type": "hf", "repo": "Comfy-Org/flux1-schnell", "include": ["flux1-schnell-fp8.safetensors"]},
        "tags": [], "engine": "ComfyUI", "min_vram_mb": 6000, "rec_ram_mb": 32768, "large": True,
    },
    {
        "id": "sdxl-vae-fp16", "name": "SDXL VAE (fp16 fix)", "kind": "vae", "format": "safetensors", "quant": "FP16",
        "params": "84M", "approx_size_mb": 335, "categories": ["image", "service"],
        "description": "Исправленный VAE для SDXL — экономит видеопамять и убирает артефакты в fp16.",
        "license": "MIT", "languages": [], "purpose": "VAE", "version": "1",
        "source": {"type": "hf", "repo": "madebyollin/sdxl-vae-fp16-fix", "include": ["sdxl_vae.safetensors"]},
        "tags": [], "engine": "ComfyUI", "min_vram_mb": 0, "rec_ram_mb": 0,
    },
    {
        "id": "cn-sd15-canny", "name": "ControlNet SD1.5 Canny", "kind": "controlnet", "format": "safetensors", "quant": "FP16",
        "params": "361M", "approx_size_mb": 723, "categories": ["image", "service"],
        "description": "ControlNet по контурам (Canny) для SD 1.5.",
        "license": "OpenRAIL", "languages": [], "purpose": "Управление композицией", "version": "1.1",
        "source": {"type": "hf", "repo": "comfyanonymous/ControlNet-v1-1_fp16_safetensors", "include": ["control_v11p_sd15_canny_fp16.safetensors"]},
        "tags": [], "engine": "ComfyUI", "min_vram_mb": 0, "rec_ram_mb": 0,
    },
    {
        "id": "realesrgan-x4", "name": "Real-ESRGAN x4", "kind": "upscale", "format": "pth (только веса)", "quant": "FP32",
        "params": "17M", "approx_size_mb": 64, "categories": ["image", "service"],
        "description": "Увеличение разрешения в 4 раза.", "license": "BSD-3-Clause", "languages": [],
        "purpose": "Апскейл", "version": "x4",
        "source": {"type": "hf", "repo": "ai-forever/Real-ESRGAN", "include": ["RealESRGAN_x4.pth"]},
        "tags": [], "engine": "ComfyUI", "min_vram_mb": 0, "rec_ram_mb": 0,
    },
    {
        "id": "u2net", "name": "U²-Net (удаление фона)", "kind": "rembg", "format": "ONNX", "quant": "FP32",
        "params": "44M", "approx_size_mb": 168, "categories": ["image", "service"],
        "description": "Сегментация объекта для удаления и замены фона. Работает на CPU через ONNX Runtime.",
        "license": "Apache-2.0", "languages": [], "purpose": "Удаление фона", "version": "1",
        "source": {"type": "url", "files": [{"url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx",
                                             "path": "u2net.onnx"}]},
        "tags": [], "engine": "ONNX Runtime", "min_vram_mb": 0, "rec_ram_mb": 2048,
    },
    # ---------------------------------------------------------------- голос
    {
        "id": "whisper-small", "name": "Whisper Small (faster-whisper)", "kind": "stt", "format": "CTranslate2", "quant": "FP16",
        "params": "244M", "approx_size_mb": 484, "categories": ["voice", "compact"],
        "description": "Распознавание речи: быстрое, хорошее качество для русского.",
        "license": "MIT", "languages": ["99 языков"], "purpose": "Голосовой ввод", "version": "v2",
        "source": {"type": "hf", "repo": "Systran/faster-whisper-small", "include": ["*.bin", "*.json", "*.txt"]},
        "tags": [], "engine": "faster-whisper", "min_vram_mb": 0, "rec_ram_mb": 4096,
    },
    {
        "id": "whisper-large-v3-turbo", "name": "Whisper Large v3 Turbo", "kind": "stt", "format": "CTranslate2", "quant": "FP16",
        "params": "809M", "approx_size_mb": 1620, "categories": ["voice", "performance"],
        "description": "Высокоточное распознавание речи.", "license": "MIT", "languages": ["99 языков"],
        "purpose": "Голосовой ввод", "version": "v3-turbo",
        "source": {"type": "hf", "repo": "deepdml/faster-whisper-large-v3-turbo-ct2", "include": ["*.bin", "*.json", "*.txt"]},
        "tags": [], "engine": "faster-whisper", "min_vram_mb": 0, "rec_ram_mb": 8192,
    },
]

_PIPER = [
    ("ru_RU", "irina", "medium", "Ирина (рус., жен.)"),
    ("ru_RU", "denis", "medium", "Денис (рус., муж.)"),
    ("ru_RU", "dmitri", "medium", "Дмитрий (рус., муж.)"),
    ("ru_RU", "ruslan", "medium", "Руслан (рус., муж.)"),
    ("en_US", "lessac", "medium", "Lessac (англ., жен.)"),
]
for loc, voice, q, title in _PIPER:
    base = f"{loc.split('_')[0]}/{loc}/{voice}/{q}/{loc}-{voice}-{q}"
    CATALOG.append({
        "id": f"piper-{loc}-{voice}", "name": f"Piper — {title}", "kind": "tts", "format": "ONNX", "quant": q,
        "params": "≈20M", "approx_size_mb": 63, "categories": ["voice", "compact"],
        "description": "Локальный синтез речи Piper.", "license": "MIT (голос — см. карточку модели)",
        "languages": [loc], "purpose": "Озвучивание ответов", "version": q,
        "source": {"type": "hf", "repo": "rhasspy/piper-voices", "include": [f"{base}.onnx", f"{base}.onnx.json"]},
        "tags": [], "engine": "Piper", "min_vram_mb": 0, "rec_ram_mb": 1024,
    })

# Рекомендуемые комплекты для мастера первого запуска
BUNDLES = {
    "cpu": ["qwen3-4b", "qwen2.5-coder-3b", "whisper-small", "piper-ru_RU-irina"],
    "4gb": ["qwen3-4b", "qwen2.5-coder-3b", "qwen2.5-vl-3b", "sd15", "whisper-small", "piper-ru_RU-irina"],
    "6gb": ["qwen3-4b", "qwen2.5-coder-7b", "gemma3-4b", "sd15", "whisper-small", "piper-ru_RU-irina", "qwen3-embed-0.6b"],
    "8gb": ["qwen3-8b", "qwen2.5-coder-7b", "gemma3-4b", "deepseek-r1-7b", "sdxl-base", "sdxl-vae-fp16",
            "whisper-small", "piper-ru_RU-irina", "qwen3-embed-0.6b"],
    "high": ["qwen3-8b", "qwen2.5-coder-14b", "gemma3-12b", "deepseek-r1-14b", "sdxl-base", "sdxl-vae-fp16",
             "whisper-large-v3-turbo", "piper-ru_RU-irina", "qwen3-embed-0.6b"],
}


def get(entry_id: str) -> dict | None:
    for e in CATALOG:
        if e["id"] == entry_id:
            return e
    return None


def compatibility(entry: dict, gpus: list[dict], ram_total_mb: int) -> dict:
    """Оценка совместимости с оборудованием пользователя."""
    vram = max((g.get("vram_total_mb") or 0) for g in gpus) if gpus else 0
    size = entry.get("approx_size_mb") or 0
    need_vram = entry.get("min_vram_mb") or 0
    rec_ram = entry.get("rec_ram_mb") or 0
    kind = entry.get("kind")
    if kind in ("stt", "tts", "rembg", "embedding", "vae", "controlnet", "upscale"):
        return {"level": "ok", "label": "Совместима"}
    if kind == "image":
        if vram == 0:
            return {"level": "slow", "label": "Только CPU — очень медленно"}
        if vram >= need_vram + 1500:
            return {"level": "ok", "label": "Отлично подходит"}
        if vram >= need_vram * 0.8 and ram_total_mb >= rec_ram * 0.9:
            return {"level": "partial", "label": "Работает с выгрузкой в RAM"}
        return {"level": "bad", "label": "Недостаточно ресурсов"}
    if vram and size + 1400 <= vram:  # запас на KV-кэш, буферы и рабочий стол Windows
        return {"level": "ok", "label": "Полностью на GPU"}
    if size * 1.1 <= vram + ram_total_mb * 0.6:
        if vram:
            return {"level": "partial", "label": "GPU + RAM (частичная выгрузка)"}
        return {"level": "slow", "label": "Только CPU"}
    return {"level": "bad", "label": "Недостаточно памяти"}
