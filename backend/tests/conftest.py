import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TESTMODELS = Path(os.environ.get("NEOAI_TESTMODELS", "/home/user/testmodels"))


@pytest.fixture()
def data_dir():
    # ignore_cleanup_errors: в Windows открытый файл SQLite нельзя удалить до закрытия соединения
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        yield Path(d)


@pytest.fixture()
def ctx(data_dir):
    from neoai.app import build_context

    return build_context(data_dir, "test-token")


@pytest.fixture()
def client(ctx):
    from fastapi.testclient import TestClient

    from neoai.app import create_app

    with TestClient(create_app(ctx)) as c:
        c.headers["x-neoai-token"] = "test-token"
        yield c


def snapshot(vram_total=6144, vram_free=5600, cc="7.5", ram=32768, gpus=1):
    g = [{"index": i, "name": "Test GPU", "vram_total_mb": vram_total, "vram_free_mb": vram_free,
          "compute_capability": cc} for i in range(gpus)]
    return {"gpus": g, "ram_total_mb": ram, "ram_available_mb": ram - 6000,
            "static": {"cpu_cores_physical": 8, "cpu_cores_logical": 16, "ram_total_mb": ram}}
