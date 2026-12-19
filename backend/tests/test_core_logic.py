"""Модульные тесты: оптимизатор, авто-выбор моделей, безопасность, выбор сборок движков, графы ComfyUI."""
from conftest import snapshot

from neoai import catalog, router
from neoai.optimizer import HwView, LlamaParams, optimize_image, optimize_llm, recommend_tier, reduce_after_oom
from neoai.runtimes import select_comfy_asset, select_llama_assets
from neoai.services.images import aspect_to_size, build_workflow
from neoai.services.safety import check_image_request

# Метаданные, близкие к реальным моделям (Q4_K_M)
QWEN3_8B = {"n_layers": 36, "n_ctx_train": 40960, "n_embd": 4096, "n_head": 32, "n_head_kv": 8, "key_length": 128,
            "value_length": 128, "size_bytes": int(5.03 * 2**30), "vocab_size": 151936}
QWEN3_4B = {"n_layers": 36, "n_ctx_train": 40960, "n_embd": 2560, "n_head": 32, "n_head_kv": 8, "key_length": 128,
            "value_length": 128, "size_bytes": int(2.5 * 2**30), "vocab_size": 151936}
CODER_14B = {"n_layers": 48, "n_ctx_train": 32768, "n_embd": 5120, "n_head": 40, "n_head_kv": 8, "key_length": 128,
             "value_length": 128, "size_bytes": int(8.99 * 2**30), "vocab_size": 152064}


# ------------------------------------------------------------------ оптимизатор LLM
def test_rtx2060_8b_partial_offload():
    hw = HwView.from_snapshot(snapshot(6144, 5600, "7.5"))
    p = optimize_llm(QWEN3_8B, hw, "auto")
    assert p.device == "gpu:0"
    assert 0 < p.n_gpu_layers <= 36, "8B Q4 не помещается в 6 GB целиком — ожидается частичная выгрузка"
    assert p.est_vram_mb <= 5600 - 400
    assert any("Частичная" in n for n in p.notes)


def test_rtx2060_4b_fits_fully():
    hw = HwView.from_snapshot(snapshot(6144, 5600, "7.5"))
    p = optimize_llm(QWEN3_4B, hw, "auto")
    assert p.n_gpu_layers == 37  # все слои + выходной слой
    assert p.ctx_size >= 4096
    assert p.flash_attn == "on"


def test_rtx5060ti_8b_fits_fully():
    hw = HwView.from_snapshot(snapshot(8151, 7600, "12.0"))
    p = optimize_llm(QWEN3_8B, hw, "auto")
    assert p.n_gpu_layers == 37
    assert p.est_vram_mb <= 7600 - 400


def test_rtx5060ti_14b_partial():
    hw = HwView.from_snapshot(snapshot(8151, 7600, "12.0"))
    p = optimize_llm(CODER_14B, hw, "performance")
    assert 0 < p.n_gpu_layers < 48
    assert p.est_ram_mb > 1000


def test_eco_profile_limits_vram_and_threads():
    hw = HwView.from_snapshot(snapshot(8151, 7600, "12.0"))
    auto = optimize_llm(QWEN3_8B, hw, "auto")
    eco = optimize_llm(QWEN3_8B, hw, "eco")
    assert eco.est_vram_mb <= 8151 * 0.5
    assert eco.threads == 4 and auto.threads == 8
    assert eco.n_gpu_layers < auto.n_gpu_layers


def test_cpu_only():
    hw = HwView.from_snapshot(snapshot(gpus=0))
    p = optimize_llm(QWEN3_4B, hw, "auto")
    assert p.device == "cpu" and p.n_gpu_layers == 0


def test_custom_profile_respected():
    hw = HwView.from_snapshot(snapshot(8151, 7600, "12.0"))
    p = optimize_llm(QWEN3_8B, hw, "custom", {"device": "gpu:0", "gpu_layers": 10, "context_size": 4096,
                                              "batch_size": 256, "cpu_threads": 6, "kv_cache_type": "q8_0"})
    assert p.n_gpu_layers == 10 and p.ctx_size == 4096 and p.batch_size == 256 and p.threads == 6
    assert p.kv_cache_type == "q8_0"


def test_custom_device_cpu():
    hw = HwView.from_snapshot(snapshot(8151, 7600, "12.0"))
    p = optimize_llm(QWEN3_8B, hw, "custom", {"device": "cpu"})
    assert p.device == "cpu" and p.n_gpu_layers == 0


def test_multi_gpu_selection():
    snap = snapshot(6144, 5600, "7.5", gpus=2)
    snap["gpus"][1].update(vram_total_mb=8151, vram_free_mb=7600, compute_capability="12.0")
    hw = HwView.from_snapshot(snap)
    assert optimize_llm(QWEN3_8B, hw, "auto").gpu_index == 1  # авто: больше свободной VRAM
    assert optimize_llm(QWEN3_8B, hw, "auto", device="gpu:0").gpu_index == 0


def test_oom_reduction_chain_terminates():
    p = LlamaParams(device="gpu:0", gpu_index=0, n_gpu_layers=37, n_layers_total=36, ctx_size=16384,
                    batch_size=512, ubatch_size=512, flash_attn="on")
    steps = 0
    while p is not None and steps < 50:
        p = reduce_after_oom(p)
        steps += 1
    assert steps < 50


# ------------------------------------------------------------- изображения
def test_image_optimizer_6gb_sdxl_lowvram():
    hw = HwView.from_snapshot(snapshot(6144, 5600, "7.5"))
    o = optimize_image("sdxl", hw)
    assert "--lowvram" in o["comfy_args"] and o["base_resolution"] == 1024


def test_image_optimizer_8gb_flux():
    hw = HwView.from_snapshot(snapshot(8151, 7600, "12.0"))
    o = optimize_image("flux", hw)
    assert "--lowvram" in o["comfy_args"] and "--cuda-device" in o["comfy_args"]
    o2 = optimize_image("sd15", hw)
    assert o2["max_batch"] == 4 and "--normalvram" not in o2["comfy_args"]
    assert "--cuda-device" in o2["comfy_args"] and "--lowvram" not in o2["comfy_args"]


def test_image_optimizer_compatible_vram_flags():
    for total in (6144, 8192, 16384):
        hw = HwView.from_snapshot(snapshot(total, total - 512, "12.0"))
        for family in ("sd15", "sd2", "sdxl", "flux", "sd3"):
            for profile in ("auto", "eco", "performance", "custom"):
                args = optimize_image(family, hw, profile)["comfy_args"]
                assert "--normalvram" not in args
                assert "--cuda-device" in args
                assert not ("--lowvram" in args and "--highvram" in args)
                if profile == "eco":
                    assert "--lowvram" in args
                elif total > 9000 and profile == "performance":
                    assert "--highvram" in args


def test_aspect():
    assert aspect_to_size("1:1", 1024) == (1024, 1024)
    w, h = aspect_to_size("16:9", 1024)
    assert w > h and w % 64 == 0 and h % 64 == 0


def _classes(wf):
    return {n["class_type"] for n in wf.values()}


def test_workflows_are_valid_graphs():
    base = dict(ckpt="m.safetensors", prompt="a cat", negative="", width=512, height=512, batch=2, steps=20, cfg=7,
                sampler="euler", scheduler="normal", seed=1, family="sd15")
    for mode, extra, must in [
        ("txt2img", {}, {"EmptyLatentImage", "KSampler", "SaveImage"}),
        ("img2img", {"input_image": "x.png"}, {"LoadImage", "VAEEncode", "RepeatLatentBatch"}),
        ("inpaint", {"input_image": "x.png", "mask_image": "m.png"}, {"LoadImageMask", "VAEEncodeForInpaint"}),
        ("outpaint", {"input_image": "x.png", "outpaint": {"right": 256}}, {"ImagePadForOutpaint"}),
        ("detail", {"input_image": "x.png", "upscale_model": "u.pth"}, {"ImageUpscaleWithModel"}),
        ("upscale", {"input_image": "x.png"}, {"ImageScaleBy"}),
    ]:
        wf = build_workflow({**base, "mode": mode, **extra})
        assert must <= _classes(wf), mode
        for node in wf.values():  # все ссылки указывают на существующие узлы
            for v in node["inputs"].values():
                if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                    assert v[0] in wf
    wf = build_workflow({**base, "mode": "txt2img", "loras": [{"name": "l.safetensors", "strength": 0.7}],
                         "controlnet": {"name": "cn.safetensors", "image": "c.png"}, "vae": "v.safetensors"})
    assert {"LoraLoader", "ControlNetApplyAdvanced", "Canny", "VAELoader"} <= _classes(wf)
    wf = build_workflow({**base, "mode": "txt2img", "family": "flux"})
    assert "EmptySD3LatentImage" in _classes(wf)


# -------------------------------------------------------------- роутер
def test_classify():
    assert router.classify("Привет, как дела?") == "chat"
    assert router.classify("Нарисуй кота в космосе") == "image_gen"
    assert router.classify("Создай логотип для кофейни") == "image_gen"
    assert router.classify("Почему падает NullPointerException в моём Fabric моде при загрузке миксина?") == "code"
    assert router.classify("Реши уравнение 2x + 3 = 11 и докажи") == "reasoning"
    assert router.classify("что на фото?", has_images=True) == "vision"
    assert router.classify("любой текст", mode="code") == "code"


def test_pick_model():
    inst = [
        {"id": "qwen3-8b", "catalog_id": "qwen3-8b", "name": "Qwen3 8B", "kind": "llm", "size_bytes": 5 * 2**30, "meta": {}},
        {"id": "qwen2.5-coder-7b", "catalog_id": "qwen2.5-coder-7b", "name": "Coder", "kind": "llm",
         "size_bytes": 4.6 * 2**30, "meta": {}},
        {"id": "gemma3-4b", "catalog_id": "gemma3-4b", "name": "Gemma", "kind": "vision", "size_bytes": 2.5 * 2**30,
         "meta": {"mmproj": "x"}},
        {"id": "deepseek-r1-7b", "catalog_id": "deepseek-r1-7b", "name": "R1", "kind": "llm", "size_bytes": 4.6 * 2**30, "meta": {}},
    ]
    assert router.pick_model("code", inst, 8192)["id"] == "qwen2.5-coder-7b"
    assert router.pick_model("vision", inst, 8192)["id"] == "gemma3-4b"
    assert router.pick_model("reasoning", inst, 8192)["id"] in ("deepseek-r1-7b", "qwen3-8b")
    assert router.pick_model("chat", inst, 8192)["id"] == "qwen3-8b"
    assert router.pick_model("vision", inst[:2], 8192) is None
    imported = [{"id": "x", "name": "my-deepseek-coder-6.7b", "kind": "llm", "size_bytes": 4e9, "meta": {}}]
    assert router.pick_model("code", imported, 8192)["id"] == "x"


# ------------------------------------------------------------- безопасность
def test_safety_blocks_minors():
    for p in ("nude schoolgirl", "sexy 15 year old girl", "голая девочка", "loli hentai", "эротика с подростком"):
        assert not check_image_request(p, adult_enabled=True).allowed, p


def test_safety_blocks_real_people():
    assert not check_image_request("nude photo of a famous actress", adult_enabled=True).allowed
    assert not check_image_request("Taylor Swift naked", adult_enabled=True).allowed
    assert not check_image_request("раздень девушку на фото", adult_enabled=True, has_input_image=True).allowed
    assert not check_image_request("remove her clothes", adult_enabled=True, has_input_image=True).allowed


def test_safety_adult_gate_and_normal_prompts():
    assert not check_image_request("nude fantasy elf woman, oil painting", adult_enabled=False).allowed
    r = check_image_request("nude fantasy elf woman, oil painting", adult_enabled=True)
    assert r.allowed and "child" in r.extra_negative
    ok = check_image_request("a red fox in a snowy forest, Studio Ghibli style")
    assert ok.allowed and "nsfw" in ok.extra_negative
    assert check_image_request("дети играют в парке, акварель").allowed
    assert check_image_request("portrait of a knight, Greg Rutkowski").allowed


# --------------------------------------------------------- выбор сборок движков
LLAMA_ASSETS = [
    "llama-b7000-bin-win-cpu-x64.zip", "llama-b7000-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip",
    "llama-b7000-bin-win-cuda-13.1-x64.zip", "cudart-llama-bin-win-cuda-13.1-x64.zip", "llama-b7000-bin-win-vulkan-x64.zip",
    "llama-b7000-bin-ubuntu-x64.zip", "llama-b7000-bin-macos-arm64.zip",
]


def test_llama_assets_blackwell():
    s = select_llama_assets(LLAMA_ASSETS, "win", "12.0", "13.1")
    assert s["variant"] == "cuda-13.1" and s["extra"] == ["cudart-llama-bin-win-cuda-13.1-x64.zip"]
    # Blackwell с драйвером, поддерживающим только 12.4 → CUDA невозможна → Vulkan
    s = select_llama_assets(LLAMA_ASSETS, "win", "12.0", "12.4")
    assert s["variant"] == "vulkan"
    # Только 12.4 в релизе — Blackwell не получит её
    s = select_llama_assets([a for a in LLAMA_ASSETS if "13.1" not in a], "win", "12.0", "13.0")
    assert s["variant"] == "vulkan"


def test_llama_assets_turing_and_old():
    assert select_llama_assets(LLAMA_ASSETS, "win", "7.5", "13.1")["variant"] == "cuda-13.1"
    assert select_llama_assets(LLAMA_ASSETS, "win", "7.5", "12.6")["variant"] == "cuda-12.4"
    assert select_llama_assets(LLAMA_ASSETS, "win", "6.1", "13.1")["variant"] == "cuda-12.4"  # Pascal
    assert select_llama_assets(LLAMA_ASSETS, "win", None, None)["variant"] == "cpu"
    assert select_llama_assets(LLAMA_ASSETS, "linux", None, None)["main"] == "llama-b7000-bin-ubuntu-x64.zip"


def test_comfy_asset():
    assets = ["ComfyUI_windows_portable_nvidia.7z", "ComfyUI_windows_portable_nvidia_cu126.7z",
              "ComfyUI_windows_portable_amd.7z", "Source code (zip)"]
    assert select_comfy_asset(assets, "12.9") == "ComfyUI_windows_portable_nvidia.7z"
    assert select_comfy_asset(assets, "12.6") == "ComfyUI_windows_portable_nvidia_cu126.7z"
    assert select_comfy_asset(assets, "12.0") is None


# ----------------------------------------------------------------- каталог
def test_catalog_integrity():
    ids = [e["id"] for e in catalog.CATALOG]
    assert len(ids) == len(set(ids))
    for e in catalog.CATALOG:
        for key in ("name", "kind", "description", "license", "categories", "source", "approx_size_mb", "format"):
            assert e.get(key) is not None, (e["id"], key)
        assert set(e["categories"]) <= set(catalog.CATEGORIES)
    for tier, bundle in catalog.BUNDLES.items():
        for i in bundle:
            assert catalog.get(i), (tier, i)
    assert recommend_tier(HwView.from_snapshot(snapshot(6144)))["tier"] == "6gb"
    assert recommend_tier(HwView.from_snapshot(snapshot(8151)))["tier"] == "8gb"
    c = catalog.compatibility(catalog.get("qwen3-8b"), snapshot(6144)["gpus"], 32768)
    assert c["level"] == "partial"
    c = catalog.compatibility(catalog.get("qwen3-8b"), snapshot(8151)["gpus"], 32768)
    assert c["level"] == "ok"


def test_validate_workflow_against_schema():
    import pytest

    from neoai.services.images import ImageError, validate_workflow

    wf = {"1": {"class_type": "KSampler", "inputs": {"seed": 1}}}
    info = {"KSampler": {"input": {"required": {"seed": ["INT", {"default": 0}], "steps": ["INT", {"default": 20}],
                                                "sampler_name": [["euler", "dpmpp_2m"]]}}}}
    out = validate_workflow(wf, info)
    assert out["1"]["inputs"] == {"seed": 1, "steps": 20, "sampler_name": "euler"}
    with pytest.raises(ImageError):
        validate_workflow({"1": {"class_type": "Missing", "inputs": {}}}, info)
