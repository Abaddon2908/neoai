"""Перенос папок моделей, движков и изображений на другой «диск» с обновлением путей."""
import asyncio
import os
import shutil
from pathlib import Path

import pytest
from conftest import TESTMODELS

from neoai.services.storage import StorageError, StorageMover, info


def test_move_models_images_runtimes(ctx, tmp_path, monkeypatch):
    src_model = TESTMODELS / "tiny-chat.gguf"
    if not src_model.exists():
        pytest.skip("тестовая модель не создана")
    m = ctx.models.import_local(str(src_model), copy=True, name="Tiny")
    assert Path(m["files"][0]).is_relative_to(ctx.settings.models_dir)
    g = ctx.images.save_to_gallery(b"\x89PNG fake", "кот", {})
    (ctx.settings.runtimes_dir / "llama.cpp" / "b1-cpu").mkdir(parents=True)
    (ctx.settings.runtimes_dir / "llama.cpp" / "b1-cpu" / "llama-server").write_text("x")
    ctx.db.kv_set("runtimes", {"llama": {"active": "b1-cpu"}})

    sizes = {f["kind"]: f for f in info(ctx.settings)}
    assert sizes["models"]["size_mb"] >= 30 and sizes["models"]["free_mb"] > 0

    mover = StorageMover(ctx)
    d = tmp_path / "D-drive" / "NeoAI"
    for kind in ("models", "images", "runtimes"):
        res = asyncio.run(mover.move(kind, str(d / kind)))
        assert res["moved"]

    m2 = ctx.models.get_installed(m["id"])
    assert m2["present"] and Path(m2["files"][0]).is_relative_to(d / "models")
    assert ctx.settings.models_dir == (d / "models").resolve()
    row = ctx.db.one("SELECT path FROM gallery WHERE id=?", (g["id"],))
    assert Path(row["path"]).is_relative_to(d / "images") and Path(row["path"]).exists()
    monkeypatch.delenv("NEOAI_LLAMA_SERVER", raising=False)
    monkeypatch.setattr(shutil, "which", lambda *_a, **_k: None)
    assert ctx.runtimes.llama_server_path() == (d / "runtimes" / "llama.cpp" / "b1-cpu" / "llama-server").resolve()

    # перенос внутрь текущей папки запрещён
    with pytest.raises(StorageError, match="внутри"):
        asyncio.run(mover.move("models", str(d / "models" / "sub")))
    # повторный перенос в ту же папку — ничего не делает
    assert asyncio.run(mover.move("models", str(d / "models")))["moved"] is False


def test_move_blocked_during_downloads(ctx, tmp_path):
    ctx.models.jobs["j1"] = {"id": "j1", "entry_id": "x", "state": "downloading", "files": []}
    with pytest.raises(StorageError, match="загрузок"):
        asyncio.run(StorageMover(ctx).move("models", str(tmp_path / "new")))


def test_storage_api(client, tmp_path):
    r = client.get("/api/storage").json()
    assert {f["kind"] for f in r["folders"]} == {"models", "runtimes", "images"}
    assert client.post("/api/storage/move", json={"kind": "images", "target": str(tmp_path / "img")}).json()["started"]


def test_install_llama_from_local_archives(ctx, tmp_path, monkeypatch):
    """Архивы, скачанные вручную в браузере: распаковка, проверка запуска, подключение."""
    import stat
    import zipfile

    monkeypatch.delenv("NEOAI_LLAMA_SERVER", raising=False)
    exe = "llama-server.exe" if os.name == "nt" else "llama-server"
    main = tmp_path / "llama-b12868-bin-win-cuda-13.5-x64.zip"
    with zipfile.ZipFile(main, "w") as z:
        info = zipfile.ZipInfo(exe)
        info.external_attr = (stat.S_IFREG | 0o755) << 16
        z.writestr(info, "#!/bin/sh\necho 'version: 12868'\n")
    cudart = tmp_path / "cudart-llama-bin-win-cuda-13.5-x64.zip"
    with zipfile.ZipFile(cudart, "w") as z:
        z.writestr("cudart64_13.dll", b"dll")
    if os.name == "nt":
        pytest.skip("скрипт-заглушка запускается только в Unix")
    res = asyncio.run(ctx.runtimes.install_llama_local([str(main), str(cudart)]))
    assert res["active"] == "b12868-cuda-13.5" and res["reason"] == "установлено из файла"
    d = ctx.settings.runtimes_dir / "llama.cpp" / "b12868-cuda-13.5"
    assert (d / "cudart64_13.dll").exists()
    monkeypatch.setattr(shutil, "which", lambda *_a, **_k: None)
    assert ctx.runtimes.llama_server_path() == d / exe
    with pytest.raises(RuntimeError, match="ZIP"):
        asyncio.run(ctx.runtimes.install_llama_local([str(tmp_path / "x.7z")]))
