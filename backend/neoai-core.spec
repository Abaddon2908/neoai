# -*- mode: python ; coding: utf-8 -*-
# Сборка NeoAI Core: pyinstaller neoai-core.spec --noconfirm --distpath ../dist-core
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

hidden = (
    collect_submodules("neoai")
    + collect_submodules("uvicorn")
    + ["pynvml", "multipart", "python_multipart", "docx", "openpyxl", "pypdf", "bs4", "yaml", "websockets", "socksio"]
)
datas, binaries = [], []
for pkg in ("faster_whisper", "piper", "onnxruntime", "docx", "openpyxl"):
    try:
        datas += collect_data_files(pkg)
        binaries += collect_dynamic_libs(pkg)
    except Exception:
        pass
for pkg in ("ctranslate2",):
    try:
        binaries += collect_dynamic_libs(pkg)
        datas += collect_data_files(pkg)
    except Exception:
        pass

a = Analysis(
    ["run_core.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "torch", "tensorflow", "pytest", "IPython", "gguf"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="neoai-core", console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="neoai-core", upx=False)
