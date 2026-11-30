#!/usr/bin/env bash
# Кросс-сборка NeoAI-Setup.exe на Linux (без Windows):
#   * оболочка Tauri — Rust, цель x86_64-pc-windows-gnu (MinGW);
#   * ядро — Python 3.12 для Windows (NuGet) + Windows-колёса зависимостей (PyPI) + исходники neoai;
#   * Microsoft Visual C++ runtime (колесо msvc-runtime) — чтобы не требовать VC++ Redistributable;
#   * установщик — NSIS (scripts/installer.nsi).
# Требуется: rustup target x86_64-pc-windows-gnu, mingw-w64, nsis, node, python3 с pip.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${WORK:-$ROOT/build-win}"
PY_VER="3.12.10"
STAGE="$WORK/stage"
DL="$WORK/dl"
PIP="${PIP:-python3 -m pip}"
mkdir -p "$DL"
rm -rf "$STAGE"
mkdir -p "$STAGE/core/app" "$STAGE/tools"

echo "== интерфейс и оболочка"
(cd "$ROOT/app" && npm ci --silent && npx vite build)
(cd "$ROOT/app/src-tauri" && cargo build --release --target x86_64-pc-windows-gnu --features tauri/custom-protocol)
cp "$ROOT/app/src-tauri/target/x86_64-pc-windows-gnu/release/neoai.exe" "$STAGE/NeoAI.exe"
cp "$(find ~/.cargo/registry/src -path '*webview2-com-sys*/x64/WebView2Loader.dll' | sort | tail -1)" "$STAGE/"
cp "$ROOT/app/src-tauri/icons/icon.ico" "$STAGE/"

echo "== Python $PY_VER для Windows"
[ -f "$DL/python.nupkg" ] || curl -sfL -o "$DL/python.nupkg" "https://api.nuget.org/v3-flatcontainer/python/$PY_VER/python.$PY_VER.nupkg"
rm -rf "$DL/np" && mkdir "$DL/np" && unzip -q "$DL/python.nupkg" -d "$DL/np"
cp -r "$DL/np/tools" "$STAGE/core/python"

echo "== зависимости ядра (колёса win_amd64)"
mkdir -p "$DL/wheels"
WHL="--only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp -d $DL/wheels -q"
$PIP download -r "$ROOT/backend/requirements.txt" $WHL
$PIP download colorama msvc-runtime --no-deps $WHL
SP="$STAGE/core/python/Lib/site-packages"
mkdir -p "$SP"
for w in "$DL"/wheels/*.whl; do
  case "$(basename "$w")" in
    msvc_runtime-*) rm -rf "$DL/vcrt" && unzip -q -o "$w" -d "$DL/vcrt" && cp "$DL"/vcrt/*.data/data/*.dll "$STAGE/core/python/" ;;
    *) unzip -q -o "$w" -d "$SP" ;;
  esac
done
for d in "$SP"/*.data; do
  [ -d "$d" ] || continue
  for sub in purelib platlib; do [ -d "$d/$sub" ] && cp -r "$d/$sub/." "$SP/"; done
  rm -rf "$d"
done

echo "== исходники ядра и инструменты"
cp -r "$ROOT/backend/neoai" "$STAGE/core/app/"
(cd "$DL" && [ -d package ] || { npm pack 7zip-bin@5.2.0 --silent >/dev/null && tar xzf 7zip-bin-5.2.0.tgz; })
cp "$DL/package/win/x64/7za.exe" "$STAGE/tools/"
find "$STAGE" -name __pycache__ -prune -exec rm -rf {} +

echo "== установщик"
mkdir -p "$ROOT/release"
makensis -V2 -DSTAGE="$STAGE" -DOUTFILE="$ROOT/release/NeoAI-Setup.exe" "$ROOT/scripts/installer.nsi"
(cd "$ROOT/release" && sha256sum NeoAI-Setup.exe | tee NeoAI-Setup.exe.sha256)
