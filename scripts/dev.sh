#!/usr/bin/env bash
# Режим разработки (Linux/macOS): ядро + интерфейс в браузере.
#   scripts/dev.sh            — ядро на :17860 и Vite на :1420 (http://localhost:1420/?token=dev)
#   NEOAI_LLAMA_SERVER=/path/llama-server scripts/dev.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r backend/requirements-dev.txt
(cd app && npm install --silent)
(cd backend && ../.venv/bin/python -m neoai --port 17860 --token dev) &
CORE=$!
trap 'kill $CORE' EXIT
cd app && VITE_NEOAI_TOKEN=dev npx vite
