"""Удаление/замена фона (синтетическая ONNX-модель с интерфейсом U²-Net) и голосовой сервис без моделей."""
import asyncio
import io

import pytest
from PIL import Image


def _fake_u2net(path):
    import onnx
    from onnx import TensorProto, helper

    inp = helper.make_tensor_value_info("input.1", TensorProto.FLOAT, [1, 3, 320, 320])
    out = helper.make_tensor_value_info("mask", TensorProto.FLOAT, [1, 1, 320, 320])
    axes = helper.make_tensor("axes", TensorProto.INT64, [1], [1])
    node = helper.make_node("ReduceMean", ["input.1", "axes"], ["mask"], keepdims=1)
    graph = helper.make_graph([node], "fake_u2net", [inp], [out], initializer=[axes])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 18)])
    model.ir_version = 9
    onnx.save(model, str(path))


def test_remove_and_replace_background(ctx, tmp_path):
    p = tmp_path / "u2net.onnx"
    _fake_u2net(p)
    ctx.models.register("U2Net test", "rembg", [str(p)])
    img = Image.new("RGB", (200, 120), "black")
    img.paste((255, 255, 255), (50, 30, 150, 90))  # «объект» — светлый прямоугольник
    buf = io.BytesIO()
    img.save(buf, "PNG")
    out = Image.open(io.BytesIO(ctx.images.remove_background(buf.getvalue())))
    assert out.mode == "RGBA" and out.size == (200, 120)
    assert out.getpixel((100, 60))[3] > out.getpixel((5, 5))[3]  # объект непрозрачнее фона
    rep = Image.open(io.BytesIO(ctx.images.replace_background(buf.getvalue(), color="#00ff00")))
    assert rep.mode == "RGB" and rep.getpixel((5, 5))[1] > 200  # фон стал зелёным
    g = ctx.images.save_to_gallery(buf.getvalue(), "t", {"mode": "remove_bg"})
    assert ctx.images.gallery()[0]["id"] == g["id"]


def test_image_generation_rejects_unsafe_before_engine(ctx):
    from neoai.services.images import ImageError

    with pytest.raises(ImageError, match="несовершеннолетних"):
        asyncio.run(ctx.images.generate({"prompt": "nude schoolgirl"}))
    with pytest.raises(ImageError, match="(?i)не установлена"):
        asyncio.run(ctx.images.generate({"prompt": "a cat"}))


def test_voice_without_models_gives_clear_errors(ctx):
    from neoai.services.voice import VoiceError, _clean_for_speech

    with pytest.raises(VoiceError, match="не установлен"):
        asyncio.run(ctx.voice.transcribe(b"\x00" * 100))
    with pytest.raises(VoiceError, match="не установлен"):
        asyncio.run(ctx.voice.synthesize("Привет"))
    assert _clean_for_speech("**Жирный** `код` [ссылка](http://x) ```py\nprint(1)\n```") == \
        "Жирный код ссылка (фрагмент кода пропущен)"
