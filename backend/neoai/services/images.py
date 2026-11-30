"""Генерация и редактирование изображений через локальный ComfyUI (API) + удаление фона (ONNX)."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import random
import subprocess
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

import httpx

from ..db import Database, new_id
from ..engines.coordinator import coordinator
from ..engines.llm import free_port
from ..events import bus
from ..hardware import hardware, no_window
from ..optimizer import HwView, optimize_image
from .safety import check_image_request

FAMILY_VRAM = {"sd15": 2600, "sd2": 3500, "sdxl": 5600, "flux": 9000, "sd3": 8000}
SAMPLERS = ["euler", "euler_ancestral", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_sde", "dpmpp_3m_sde", "heun", "lcm", "ddim", "uni_pc"]
SCHEDULERS = ["normal", "karras", "exponential", "sgm_uniform", "simple", "beta"]

PRESETS: dict[str, dict[str, Any]] = {
    "auto": {"label": "Автоматический", "suffix": "", "neg": ""},
    "fast": {"label": "Быстрая генерация", "suffix": "", "neg": "", "steps_mul": 0.5},
    "quality": {"label": "Высокое качество", "suffix": ", highly detailed, sharp focus, masterpiece",
                "neg": "blurry, lowres, jpeg artifacts", "steps_mul": 1.5},
    "photo": {"label": "Фотореализм", "suffix": ", photorealistic, natural lighting, 35mm photo, high detail skin texture",
              "neg": "cartoon, painting, illustration, 3d render, cgi", "cfg": 5.5},
    "3d": {"label": "3D", "suffix": ", 3d render, octane render, global illumination, subsurface scattering",
           "neg": "photo, flat, sketch"},
    "anime": {"label": "Аниме", "suffix": ", anime style, cel shading, vibrant colors, clean lineart",
              "neg": "photo, realistic, 3d"},
    "illustration": {"label": "Иллюстрация", "suffix": ", digital illustration, concept art, painterly",
                     "neg": "photo, lowres"},
    "logo": {"label": "Логотип", "suffix": ", minimalist vector logo, flat design, simple shapes, centered, white background",
             "neg": "photo, realistic, gradient noise, text artifacts, watermark", "square": True},
    "game": {"label": "Игровая графика", "suffix": ", game asset, stylized, concept art for video game, highly detailed",
             "neg": "photo, blurry"},
}
FAMILY_DEFAULTS = {
    "sd15": {"steps": 25, "cfg": 7.0, "sampler": "dpmpp_2m", "scheduler": "karras"},
    "sdxl": {"steps": 28, "cfg": 6.5, "sampler": "dpmpp_2m", "scheduler": "karras"},
    "flux": {"steps": 4, "cfg": 1.0, "sampler": "euler", "scheduler": "simple"},
    "turbo": {"steps": 2, "cfg": 1.0, "sampler": "euler_ancestral", "scheduler": "normal"},
}


class ImageError(RuntimeError):
    pass


def guess_family(name: str, meta: dict | None = None) -> str:
    if meta and meta.get("family"):
        return meta["family"]
    n = name.lower()
    if "flux" in n:
        return "flux"
    if "sd3" in n or "sd_3" in n:
        return "sd3"
    if "xl" in n or "pony" in n or "illustrious" in n:
        return "sdxl"
    return "sd15"


# ----------------------------------------------------------------- построение графов ComfyUI
class G:
    """Помощник для сборки графа в формате API ComfyUI."""

    def __init__(self) -> None:
        self.nodes: dict[str, dict] = {}
        self._n = 0

    def add(self, cls: str, **inputs: Any) -> str:
        self._n += 1
        nid = str(self._n)
        self.nodes[nid] = {"class_type": cls, "inputs": inputs}
        return nid


def build_workflow(p: dict) -> dict:
    """p: mode, ckpt, family, prompt, negative, width, height, batch, steps, cfg, sampler, scheduler, seed,
    denoise, loras[{name,strength}], vae, input_image, mask_image, outpaint{l,t,r,b}, upscale_model,
    controlnet{name,image,strength}, prefix."""
    g = G()
    mode = p.get("mode", "txt2img")
    if mode == "upscale":
        img = g.add("LoadImage", image=p["input_image"])
        if p.get("upscale_model"):
            um = g.add("UpscaleModelLoader", model_name=p["upscale_model"])
            up = g.add("ImageUpscaleWithModel", upscale_model=[um, 0], image=[img, 0])
            if p.get("scale_by") and p["scale_by"] != 4:
                up = g.add("ImageScaleBy", image=[up, 0], upscale_method="lanczos", scale_by=p["scale_by"] / 4)
        else:
            up = g.add("ImageScaleBy", image=[img, 0], upscale_method="lanczos", scale_by=p.get("scale_by", 2))
        g.add("SaveImage", images=[up, 0], filename_prefix=p.get("prefix", "neoai"))
        return g.nodes

    ck = g.add("CheckpointLoaderSimple", ckpt_name=p["ckpt"])
    model, clip, vae = [ck, 0], [ck, 1], [ck, 2]
    for lora in p.get("loras") or []:
        ll = g.add("LoraLoader", model=model, clip=clip, lora_name=lora["name"],
                   strength_model=float(lora.get("strength", 0.8)), strength_clip=float(lora.get("strength", 0.8)))
        model, clip = [ll, 0], [ll, 1]
    if p.get("vae"):
        vae = [g.add("VAELoader", vae_name=p["vae"]), 0]
    pos = [g.add("CLIPTextEncode", text=p["prompt"], clip=clip), 0]
    neg = [g.add("CLIPTextEncode", text=p.get("negative", ""), clip=clip), 0]

    if p.get("controlnet"):
        cn = p["controlnet"]
        cimg = g.add("LoadImage", image=cn["image"])
        src = [cimg, 0]
        if cn.get("preprocess", "canny") == "canny":
            src = [g.add("Canny", image=src, low_threshold=0.4, high_threshold=0.8), 0]
        cnl = g.add("ControlNetLoader", control_net_name=cn["name"])
        apply = g.add("ControlNetApplyAdvanced", positive=pos, negative=neg, control_net=[cnl, 0], image=src,
                      strength=float(cn.get("strength", 0.8)), start_percent=0.0, end_percent=1.0)
        pos, neg = [apply, 0], [apply, 1]

    denoise = 1.0
    batch = int(p.get("batch", 1))
    if mode == "txt2img":
        cls = "EmptySD3LatentImage" if p.get("family") in ("flux", "sd3") else "EmptyLatentImage"
        latent = [g.add(cls, width=int(p["width"]), height=int(p["height"]), batch_size=batch), 0]
    elif mode in ("img2img", "reference", "detail"):
        img = [g.add("LoadImage", image=p["input_image"]), 0]
        if mode == "detail":
            if p.get("upscale_model"):
                um = g.add("UpscaleModelLoader", model_name=p["upscale_model"])
                img = [g.add("ImageUpscaleWithModel", upscale_model=[um, 0], image=img), 0]
                img = [g.add("ImageScaleBy", image=img, upscale_method="lanczos", scale_by=0.5), 0]
            else:
                img = [g.add("ImageScaleBy", image=img, upscale_method="lanczos", scale_by=1.5), 0]
        elif p.get("width") and p.get("height"):
            img = [g.add("ImageScale", image=img, upscale_method="lanczos", width=int(p["width"]),
                         height=int(p["height"]), crop="center"), 0]
        latent = [g.add("VAEEncode", pixels=img, vae=vae), 0]
        if batch > 1:
            latent = [g.add("RepeatLatentBatch", samples=latent, amount=batch), 0]
        denoise = float(p.get("denoise", {"img2img": 0.6, "reference": 0.65, "detail": 0.3}[mode]))
    elif mode in ("inpaint", "outpaint"):
        img = [g.add("LoadImage", image=p["input_image"]), 0]
        if mode == "outpaint":
            o = p.get("outpaint") or {}
            pad = g.add("ImagePadForOutpaint", image=img, left=int(o.get("left", 0)), top=int(o.get("top", 0)),
                        right=int(o.get("right", 256)), bottom=int(o.get("bottom", 0)), feathering=40)
            img, mask = [pad, 0], [pad, 1]
        else:
            mask = [g.add("LoadImageMask", image=p["mask_image"], channel="red"), 0]
        latent = [g.add("VAEEncodeForInpaint", pixels=img, vae=vae, mask=mask, grow_mask_by=8), 0]
        if batch > 1:
            latent = [g.add("RepeatLatentBatch", samples=latent, amount=batch), 0]
        denoise = float(p.get("denoise", 1.0))
    else:
        raise ImageError(f"Неизвестный режим: {mode}")

    ks = g.add("KSampler", model=model, positive=pos, negative=neg, latent_image=latent, seed=int(p["seed"]),
               steps=int(p["steps"]), cfg=float(p["cfg"]), sampler_name=p["sampler"], scheduler=p["scheduler"],
               denoise=denoise)
    dec = g.add("VAEDecode", samples=[ks, 0], vae=vae)
    g.add("SaveImage", images=[dec, 0], filename_prefix=p.get("prefix", "neoai"))
    return g.nodes


def validate_workflow(wf: dict, object_info: dict) -> dict:
    """Сверяет граф со схемой узлов установленной версии ComfyUI.

    * неизвестный узел → понятная ошибка;
    * обязательный параметр, появившийся в новой версии, → заполняется значением по умолчанию из схемы.
    """
    out = {}
    for nid, node in wf.items():
        cls = node["class_type"]
        info = object_info.get(cls)
        if info is None:
            raise ImageError(f"Установленная версия ComfyUI не содержит узел {cls}. Обновите ComfyUI в «Настройки → Движки».")
        inputs = dict(node["inputs"])
        for name, spec in (info.get("input", {}).get("required") or {}).items():
            if name in inputs:
                continue
            opts = spec[1] if isinstance(spec, list) and len(spec) > 1 and isinstance(spec[1], dict) else {}
            if "default" in opts:
                inputs[name] = opts["default"]
            elif isinstance(spec, list) and spec and isinstance(spec[0], list) and spec[0]:
                inputs[name] = spec[0][0]  # список вариантов — берём первый
            else:
                raise ImageError(f"Узлу {cls} требуется параметр «{name}», который NeoAI не умеет заполнить")
        out[nid] = {"class_type": cls, "inputs": inputs}
    return out


# ----------------------------------------------------------------- ComfyUI процесс
class ComfyManager:
    def __init__(self, settings, runtimes):
        self.settings = settings
        self.runtimes = runtimes
        self.proc: subprocess.Popen | None = None
        self.port: int | None = None
        self.args: list[str] = []
        self.log: deque[str] = deque(maxlen=400)
        self._lock = asyncio.Lock()
        self._object_info: dict | None = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _paths_yaml(self) -> Path:
        base = self.settings.models_dir / "comfy"
        for sub in ("checkpoints", "loras", "vae", "controlnet", "upscale_models", "embeddings"):
            (base / sub).mkdir(parents=True, exist_ok=True)
        y = self.settings.data_dir / "comfy_extra_model_paths.yaml"
        y.write_text(
            "neoai:\n"
            f"  base_path: {json.dumps(str(base))}\n"
            "  checkpoints: checkpoints\n  loras: loras\n  vae: vae\n  controlnet: controlnet\n"
            "  upscale_models: upscale_models\n  embeddings: embeddings\n", "utf-8")
        return y

    async def ensure(self, extra_args: list[str]) -> None:
        async with self._lock:
            if self.running() and self.args == extra_args:
                return
            await self.stop()
            py = self.runtimes.comfy_python()
            cdir = self.runtimes.comfy_dir()
            if not py or not cdir:
                raise ImageError("ComfyUI не установлен. Откройте «Настройки → Движки» и установите генератор изображений.")
            self.port = free_port(int(self.settings.get("images.comfy_port") or 8189))
            out_dir = self.settings.data_dir / "comfy_output"
            in_dir = self.settings.data_dir / "comfy_input"
            out_dir.mkdir(exist_ok=True)
            in_dir.mkdir(exist_ok=True)
            cmd = [*py, str(cdir / "main.py"), "--listen", "127.0.0.1", "--port", str(self.port),
                   "--output-directory", str(out_dir), "--input-directory", str(in_dir),
                   "--extra-model-paths-config", str(self._paths_yaml()), "--disable-auto-launch", *extra_args]
            self.log.clear()
            self.log.append("$ " + " ".join(cmd))
            env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
            self.proc = subprocess.Popen(cmd, cwd=str(cdir), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, env=env, **no_window())
            import threading

            threading.Thread(target=self._pump, daemon=True, name="pump-comfy").start()
            self.args = list(extra_args)
            bus.publish("image_status", state="starting")
            t0 = time.monotonic()
            async with httpx.AsyncClient(timeout=3) as c:
                while time.monotonic() - t0 < 300:
                    if self.proc.poll() is not None:
                        raise ImageError("ComfyUI завершился при запуске:\n" + "\n".join(list(self.log)[-25:]))
                    try:
                        if (await c.get(self.base + "/system_stats")).status_code == 200:
                            bus.publish("image_status", state="ready")
                            return
                    except httpx.HTTPError:
                        pass
                    await asyncio.sleep(0.7)
            raise ImageError("ComfyUI не ответил за 5 минут")

    def _pump(self) -> None:
        p = self.proc
        if not p or not p.stdout:
            return
        for raw in iter(p.stdout.readline, b""):
            self.log.append(raw.decode("utf-8", errors="replace").rstrip())

    async def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                await asyncio.to_thread(self.proc.wait, 20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        self._object_info = None

    async def free(self) -> None:
        """Выгружает модели ComfyUI из видеопамяти (процесс остаётся запущенным)."""
        if not self.running():
            return
        async with httpx.AsyncClient(timeout=30) as c:
            await c.post(self.base + "/free", json={"unload_models": True, "free_memory": True})

    async def upload(self, data: bytes, name: str) -> str:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(self.base + "/upload/image", files={"image": (name, data, "image/png")},
                             data={"overwrite": "true"})
            r.raise_for_status()
            j = r.json()
            return (j.get("subfolder") + "/" if j.get("subfolder") else "") + j["name"]

    async def object_info(self, node: str) -> dict:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(f"{self.base}/object_info/{node}")
            r.raise_for_status()
            return r.json().get(node, {})

    async def execute(self, workflow: dict, on_progress=None) -> list[bytes]:
        import websockets

        if self._object_info is None:
            async with httpx.AsyncClient(timeout=60) as c:
                self._object_info = (await c.get(self.base + "/object_info")).json()
        workflow = validate_workflow(workflow, self._object_info)
        cid = uuid.uuid4().hex
        images: list[bytes] = []
        async with websockets.connect(f"ws://127.0.0.1:{self.port}/ws?clientId={cid}", max_size=64 * 2**20) as ws:
            async with httpx.AsyncClient(timeout=60) as c:
                r = await c.post(self.base + "/prompt", json={"prompt": workflow, "client_id": cid})
                if r.status_code != 200:
                    raise ImageError(f"ComfyUI отклонил задание: {r.text[:800]}")
                pid = r.json()["prompt_id"]
            while True:
                msg = await asyncio.wait_for(ws.recv(), timeout=1800)
                if isinstance(msg, bytes):
                    # бинарный кадр предпросмотра: 4 байта тип события + 4 байта формат + изображение
                    if on_progress and len(msg) > 8:
                        await on_progress({"preview": base64.b64encode(msg[8:]).decode()})
                    continue
                ev = json.loads(msg)
                t, d = ev.get("type"), ev.get("data", {})
                if d.get("prompt_id") not in (None, pid):
                    continue
                if t == "progress" and on_progress:
                    await on_progress({"step": d.get("value"), "total": d.get("max")})
                elif t == "execution_error":
                    raise ImageError(f"{d.get('exception_type', '')}: {d.get('exception_message', '')}".strip())
                elif t == "execution_interrupted":
                    raise ImageError("Генерация остановлена")
                elif t == "executing" and d.get("node") is None:
                    break
                elif t == "execution_success":
                    break
        async with httpx.AsyncClient(timeout=60) as c:
            hist = (await c.get(f"{self.base}/history/{pid}")).json().get(pid, {})
            for out in hist.get("outputs", {}).values():
                for im in out.get("images", []):
                    if im.get("type") != "output":
                        continue
                    v = await c.get(self.base + "/view", params={"filename": im["filename"],
                                                                "subfolder": im.get("subfolder", ""), "type": "output"})
                    v.raise_for_status()
                    images.append(v.content)
        return images

    async def interrupt(self) -> None:
        if self.running():
            async with httpx.AsyncClient(timeout=10) as c:
                await c.post(self.base + "/interrupt")


# ----------------------------------------------------------------- сервис изображений
class ImageService:
    def __init__(self, settings, db: Database, models, runtimes):
        self.settings = settings
        self.db = db
        self.models = models
        self.comfy = ComfyManager(settings, runtimes)
        self.current_job: dict | None = None
        self._rembg = None

    def available_models(self) -> dict:
        def names(kind: str) -> list[dict]:
            return [{"id": m["id"], "name": m["name"], "file": Path(m["files"][0]).name,
                     "family": guess_family(m["name"], m["meta"]), "turbo": m["meta"].get("turbo", False)}
                    for m in self.models.installed(kind) if m["present"]]
        return {"checkpoints": names("image"), "loras": names("lora"), "vae": names("vae"),
                "controlnets": names("controlnet"), "upscalers": names("upscale"),
                "rembg": bool(self.models.installed("rembg")), "presets": {k: v["label"] for k, v in PRESETS.items()},
                "samplers": SAMPLERS, "schedulers": SCHEDULERS}

    def resolve_params(self, req: dict) -> dict:
        ckpts = self.available_models()["checkpoints"]
        mode = req.get("mode", "txt2img")
        p: dict[str, Any] = {"mode": mode}
        if mode != "upscale":
            if not ckpts:
                raise ImageError("Не установлена модель генерации изображений. Установите её в «Библиотеке нейросетей».")
            ck = next((c for c in ckpts if c["id"] == req.get("model")), None) or \
                next((c for c in ckpts if c["id"] == self.settings.get("images.default_model")), None) or ckpts[0]
            family = ck["family"]
            d = FAMILY_DEFAULTS["turbo" if ck["turbo"] else family if family in FAMILY_DEFAULTS else "sd15"]
            preset = PRESETS.get(req.get("preset") or "auto", PRESETS["auto"])
            hw = HwView.from_snapshot(hardware.snapshot())
            opt = optimize_image(family, hw, self.settings.get("performance_profile"), self.settings.get("devices.image") or "auto")
            base = opt["base_resolution"]
            w, h = req.get("width"), req.get("height")
            if not w or not h:
                ratio = req.get("aspect") or ("1:1" if preset.get("square") else "1:1")
                w, h = aspect_to_size(ratio, base)
            steps = int(req.get("steps") or max(1, round(d["steps"] * preset.get("steps_mul", 1.0))))
            if ck["turbo"] or family == "flux":
                steps = int(req.get("steps") or d["steps"])
            negative = req.get("negative") or ""
            if family != "flux" and preset.get("neg"):
                negative = ", ".join(x for x in (negative, preset["neg"]) if x)
            p.update(ckpt=ck["file"], model_name=ck["name"], family=family, width=_r8(w), height=_r8(h),
                     prompt=(req.get("prompt") or "").strip() + preset["suffix"], negative=negative,
                     batch=max(1, min(int(req.get("count") or 1), max(opt["max_batch"], 1) if not req.get("count") else 8)),
                     steps=steps, cfg=float(req.get("cfg") or preset.get("cfg") or d["cfg"]),
                     sampler=req.get("sampler") or d["sampler"], scheduler=req.get("scheduler") or d["scheduler"],
                     seed=int(req["seed"]) if req.get("seed") not in (None, "", -1) else random.randint(0, 2**48),
                     loras=req.get("loras") or [], vae=req.get("vae") or None, comfy_args=opt["comfy_args"],
                     notes=opt["notes"], denoise=req.get("denoise"))
            if p["denoise"] is None:
                p.pop("denoise")
            if family == "flux":
                p["negative"] = ""
        else:
            hw = HwView.from_snapshot(hardware.snapshot())
            opt = optimize_image("sd15", hw, self.settings.get("performance_profile"), self.settings.get("devices.image") or "auto")
            p.update(comfy_args=opt["comfy_args"], family="sd15", scale_by=float(req.get("scale_by") or 2), notes=[])
        ups = self.available_models()["upscalers"]
        if ups and mode in ("upscale", "detail"):
            p["upscale_model"] = ups[0]["file"]
        if req.get("outpaint"):
            p["outpaint"] = req["outpaint"]
        if req.get("controlnet"):
            p["controlnet"] = req["controlnet"]
        return p

    async def generate(self, req: dict, on_progress=None) -> dict:
        has_input = bool(req.get("input_image_b64"))
        verdict = check_image_request(req.get("prompt", ""), req.get("negative", ""),
                                      bool(self.settings.get("images.adult_content") and self.settings.get("images.age_confirmed")),
                                      has_input)
        if not verdict.allowed:
            raise ImageError(verdict.reason or "Запрос отклонён")
        p = self.resolve_params(req)
        if verdict.extra_negative and p.get("family") != "flux":
            p["negative"] = ", ".join(x for x in (p.get("negative"), verdict.extra_negative) if x)
        gpu_idx = None
        if "--cpu" not in p["comfy_args"] and "--cuda-device" in p["comfy_args"]:
            gpu_idx = int(p["comfy_args"][p["comfy_args"].index("--cuda-device") + 1])
        need = FAMILY_VRAM.get(p.get("family", "sd15"), 4000)
        released = await coordinator.acquire("image", gpu_idx, need)
        t0 = time.monotonic()
        peak = {"vram": None}
        stop = asyncio.Event()

        async def sample_vram():
            while not stop.is_set():
                for g in hardware.gpus():
                    if gpu_idx is None or g.index == gpu_idx:
                        if g.vram_used_mb is not None:
                            peak["vram"] = max(peak["vram"] or 0, g.vram_used_mb)
                await asyncio.sleep(0.5)

        sampler_task = asyncio.create_task(sample_vram())
        self.current_job = {"started": time.time(), "params": {k: v for k, v in p.items() if k != "comfy_args"}}
        attempt = 0
        try:
            while True:
                attempt += 1
                await self.comfy.ensure(p["comfy_args"])
                coordinator.register("image", gpu_idx, need, self.comfy.free, "генератор изображений")
                if req.get("input_image_b64"):
                    p["input_image"] = await self.comfy.upload(base64.b64decode(req["input_image_b64"]), f"in_{new_id()[:8]}.png")
                if req.get("mask_b64"):
                    p["mask_image"] = await self.comfy.upload(base64.b64decode(req["mask_b64"]), f"mask_{new_id()[:8]}.png")
                if p.get("controlnet") and req.get("control_image_b64"):
                    p["controlnet"]["image"] = await self.comfy.upload(base64.b64decode(req["control_image_b64"]),
                                                                       f"cn_{new_id()[:8]}.png")
                wf = build_workflow(p)
                try:
                    imgs = await self.comfy.execute(wf, on_progress)
                    break
                except ImageError as e:
                    if "OutOfMemory" in str(e) or "out of memory" in str(e).lower():
                        if attempt >= 3:
                            raise ImageError("Недостаточно видеопамяти даже после снижения параметров") from e
                        p["batch"] = 1
                        if p.get("width"):
                            p["width"], p["height"] = _r8(p["width"] * 0.8), _r8(p["height"] * 0.8)
                        if "--lowvram" not in p["comfy_args"]:
                            p["comfy_args"] = [a for a in p["comfy_args"] if a not in ("--normalvram", "--highvram")] + ["--lowvram"]
                        bus.notify("Нехватка видеопамяти при генерации — снижены разрешение и пакет, включён lowvram. Повтор…",
                                   "warning")
                        continue
                    raise
        finally:
            stop.set()
            await sampler_task
            self.current_job = None
        elapsed = round(time.monotonic() - t0, 2)
        saved = []
        day_dir = self.settings.images_dir / time.strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        public = {k: v for k, v in p.items() if k not in ("comfy_args", "input_image", "mask_image")}
        for i, data in enumerate(imgs):
            gid = new_id()
            path = day_dir / f"{time.strftime('%H%M%S')}_{gid[:6]}_{i}.png"
            path.write_bytes(data)
            self.db.execute("INSERT INTO gallery(id,path,prompt,params,created_at) VALUES(?,?,?,?,?)",
                            (gid, str(path), req.get("prompt", ""), json.dumps({**public, "elapsed_s": elapsed}, ensure_ascii=False),
                             time.time()))
            saved.append({"id": gid, "path": str(path)})
        return {"images": saved, "elapsed_s": elapsed, "peak_vram_mb": peak["vram"], "params": public,
                "released": released, "notes": p.get("notes", [])}

    # --------------------------------------------------------------- фон
    def _load_rembg(self):
        import onnxruntime as ort

        models = self.models.installed("rembg")
        if not models:
            raise ImageError("Модель удаления фона не установлена (U²-Net в «Библиотеке нейросетей»)")
        path = models[0]["files"][0]
        if self._rembg is None or self._rembg[0] != path:
            providers = [p for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in ort.get_available_providers()]
            self._rembg = (path, ort.InferenceSession(path, providers=providers))
        return self._rembg[1]

    def remove_background(self, data: bytes) -> bytes:
        import numpy as np
        from PIL import Image

        sess = self._load_rembg()
        img = Image.open(io.BytesIO(data)).convert("RGB")
        inp = sess.get_inputs()[0]
        size = inp.shape[2] if isinstance(inp.shape[2], int) else 320
        x = np.asarray(img.resize((size, size), Image.LANCZOS), dtype=np.float32) / 255.0
        x = (x - np.array([0.485, 0.456, 0.406])) / np.array([0.229, 0.224, 0.225])
        x = x.transpose(2, 0, 1)[None].astype(np.float32)
        pred = sess.run(None, {inp.name: x})[0][0, 0]
        pred = (pred - pred.min()) / (pred.max() - pred.min() + 1e-8)
        mask = Image.fromarray((pred * 255).astype("uint8")).resize(img.size, Image.LANCZOS)
        out = img.convert("RGBA")
        out.putalpha(mask)
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()

    def replace_background(self, data: bytes, background: bytes | None = None, color: str = "#ffffff") -> bytes:
        from PIL import Image

        fg = Image.open(io.BytesIO(self.remove_background(data))).convert("RGBA")
        if background:
            bg = Image.open(io.BytesIO(background)).convert("RGBA")
            bg = _cover(bg, fg.size)
        else:
            bg = Image.new("RGBA", fg.size, color)
        bg.alpha_composite(fg)
        buf = io.BytesIO()
        bg.convert("RGB").save(buf, "PNG")
        return buf.getvalue()

    def save_to_gallery(self, data: bytes, prompt: str, params: dict) -> dict:
        gid = new_id()
        day_dir = self.settings.images_dir / time.strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        path = day_dir / f"{time.strftime('%H%M%S')}_{gid[:6]}.png"
        path.write_bytes(data)
        self.db.execute("INSERT INTO gallery(id,path,prompt,params,created_at) VALUES(?,?,?,?,?)",
                        (gid, str(path), prompt, json.dumps(params, ensure_ascii=False), time.time()))
        return {"id": gid, "path": str(path)}

    def gallery(self, limit: int = 200, offset: int = 0) -> list[dict]:
        rows = self.db.query("SELECT * FROM gallery ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset))
        for r in rows:
            r["params"] = json.loads(r["params"] or "{}")
            r["exists"] = Path(r["path"]).exists()
        return rows

    def delete_image(self, gid: str) -> None:
        r = self.db.one("SELECT * FROM gallery WHERE id=?", (gid,))
        if r:
            p = Path(r["path"])
            if p.exists() and self.settings.images_dir.resolve() in p.resolve().parents:
                p.unlink()
            self.db.execute("DELETE FROM gallery WHERE id=?", (gid,))


def aspect_to_size(ratio: str, base: int) -> tuple[int, int]:
    try:
        a, b = (float(x) for x in ratio.split(":"))
    except ValueError:
        a, b = 1.0, 1.0
    area = base * base
    w = (area * a / b) ** 0.5
    h = area / w
    return _r8(w), _r8(h)


def _r8(v: float) -> int:
    return max(64, int(round(v / 64)) * 64)


def _cover(img, size):
    from PIL import Image

    tw, th = size
    scale = max(tw / img.width, th / img.height)
    img = img.resize((int(img.width * scale) + 1, int(img.height * scale) + 1), Image.LANCZOS)
    left = (img.width - tw) // 2
    top = (img.height - th) // 2
    return img.crop((left, top, left + tw, top + th))
