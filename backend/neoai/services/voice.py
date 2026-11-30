"""Голос: распознавание (faster-whisper) и синтез речи (Piper). Всё локально.

Запись с микрофона и воспроизведение (выбор устройств) выполняются в интерфейсе через WebAudio,
сюда приходит готовый аудиофайл.
"""
from __future__ import annotations

import asyncio
import io
import time
import wave
from pathlib import Path

from ..events import bus


class VoiceError(RuntimeError):
    pass


class VoiceService:
    def __init__(self, settings, model_mgr):
        self.settings = settings
        self.models = model_mgr
        self._stt = None
        self._stt_key = None
        self._tts = None
        self._tts_key = None
        self._lock = asyncio.Lock()

    # ----------------------------------------------------------------- STT
    def stt_available(self) -> dict:
        try:
            import faster_whisper  # noqa: F401

            lib = True
        except Exception:  # noqa: BLE001
            lib = False
        return {"library": lib, "models": [m["id"] for m in self.models.installed("stt")]}

    def _load_stt(self):
        try:
            from faster_whisper import WhisperModel
        except Exception as e:  # noqa: BLE001
            raise VoiceError("Модуль faster-whisper не установлен") from e
        wanted = self.settings.get("voice.stt_model")
        models = self.models.installed("stt")
        if not models:
            raise VoiceError("Модель распознавания речи не установлена. Установите Whisper в «Библиотеке нейросетей».")
        m = next((x for x in models if x["id"] == wanted), models[0])
        mdir = m["meta"].get("dir") or str(Path(m["files"][0]).parent)
        dev = self.settings.get("devices.stt") or "auto"
        key = (mdir, dev)
        if self._stt is not None and self._stt_key == key:
            return self._stt
        attempts = []
        if dev in ("auto",) or dev.startswith("gpu"):
            idx = int(dev.split(":")[1]) if dev.startswith("gpu:") else 0
            attempts.append(("cuda", "float16", idx))
        attempts.append(("cpu", "int8", 0))
        last = None
        for device, ctype, idx in attempts:
            try:
                self._stt = WhisperModel(mdir, device=device, compute_type=ctype, device_index=idx)
                self._stt_key = key
                self.stt_device = device
                return self._stt
            except Exception as e:  # noqa: BLE001  — например, нет cuBLAS/cuDNN → CPU
                last = e
        raise VoiceError(f"Не удалось загрузить модель распознавания: {last}")

    async def transcribe(self, audio: bytes, language: str | None = None) -> dict:
        async with self._lock:
            model = await asyncio.to_thread(self._load_stt)
            t0 = time.monotonic()

            def run():
                segs, info = model.transcribe(io.BytesIO(audio), language=language or self.settings.get("voice.language") or None,
                                              vad_filter=True, beam_size=5)
                return " ".join(s.text.strip() for s in segs).strip(), info

            text, info = await asyncio.to_thread(run)
            return {"text": text, "language": info.language, "duration_s": round(info.duration, 2),
                    "processing_s": round(time.monotonic() - t0, 2), "device": getattr(self, "stt_device", None)}

    # ----------------------------------------------------------------- TTS
    def voices(self) -> list[dict]:
        out = []
        for m in self.models.installed("tts"):
            onnx = next((f for f in m["files"] if f.endswith(".onnx")), None)
            if onnx:
                out.append({"id": m["id"], "name": m["name"], "path": onnx})
        return out

    def _load_tts(self, voice_id: str | None):
        try:
            from piper import PiperVoice  # type: ignore
        except Exception as e:  # noqa: BLE001
            raise VoiceError("Модуль Piper не установлен") from e
        voices = self.voices()
        if not voices:
            raise VoiceError("Голос не установлен. Установите голос Piper в «Библиотеке нейросетей».")
        v = next((x for x in voices if x["id"] == voice_id), voices[0])
        if self._tts is not None and self._tts_key == v["path"]:
            return self._tts
        cfg = v["path"] + ".json"
        self._tts = PiperVoice.load(v["path"], config_path=cfg if Path(cfg).exists() else None)
        self._tts_key = v["path"]
        return self._tts

    async def synthesize(self, text: str, voice_id: str | None = None, speed: float | None = None) -> bytes:
        text = _clean_for_speech(text)
        if not text:
            raise VoiceError("Нет текста для озвучивания")
        speed = speed or float(self.settings.get("voice.tts_speed") or 1.0)
        voice = await asyncio.to_thread(self._load_tts, voice_id or self.settings.get("voice.tts_voice"))

        def run() -> bytes:
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                length_scale = 1.0 / max(0.3, min(3.0, speed))
                try:  # piper-tts ≥ 1.3
                    from piper import SynthesisConfig  # type: ignore

                    voice.synthesize_wav(text, wf, syn_config=SynthesisConfig(length_scale=length_scale))
                except ImportError:  # piper-tts 1.2
                    voice.synthesize(text, wf, length_scale=length_scale)
            return buf.getvalue()

        data = await asyncio.to_thread(run)
        bus.publish("tts_done", chars=len(text))
        return data


def _clean_for_speech(text: str) -> str:
    import re

    text = re.sub(r"```.*?```", " (фрагмент кода пропущен) ", text or "", flags=re.S)
    text = re.sub(r"<think>.*?</think>", " ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[#*_>|~]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:5000]
