# Сборка и разработка

## Готовый установщик через GitHub Actions (рекомендуется)

1. Загрузите репозиторий на GitHub.
2. Запустите workflow **«Сборка NeoAI для Windows»** (вкладка Actions → Run workflow) или создайте тег `v0.1.0`.
3. Workflow на `windows-latest`: тесты ядра → интеграционные тесты с CPU-сборкой llama.cpp для Windows → сборка ядра PyInstaller → проверка запуска `neoai-core.exe` → сборка интерфейса и установщика NSIS → артефакт `NeoAI-Setup.exe` + `.sha256`. Для тега — публикация в Releases.

## Локальная сборка на Windows

Однократно установить: Python 3.12, Node.js 22 LTS, Rust (rustup), Visual Studio Build Tools с компонентом «Разработка классических приложений на C++».

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

Результат: `release\NeoAI-Setup.exe`. Флаг `-SkipTests` пропускает тесты.

## Кросс-сборка на Linux (без Windows)

```bash
sudo apt install mingw-w64 nsis
rustup target add x86_64-pc-windows-gnu
scripts/build-local-exe.sh
```

Оболочка компилируется под Windows через MinGW. Ядро собирается из официального Python 3.12 для Windows (NuGet), Windows-колёс зависимостей (PyPI) и Microsoft Visual C++ runtime, поэтому пользователю не нужен VC++ Redistributable. Установщик создаёт NSIS (`scripts/installer.nsi`), результат — `release/NeoAI-Setup.exe`. Такая сборка не проходит проверку запуском на Windows, поэтому основной путь — GitHub Actions.

## Режим разработки

Linux/macOS: `scripts/dev.sh` → откройте `http://localhost:1420/?token=dev`.

Windows (два терминала):

```powershell
cd backend; python -m neoai --port 17860 --token dev
```

```powershell
cd app; $env:VITE_NEOAI_TOKEN="dev"; npx vite
```

Настольное окно в режиме разработки: `cd app; npx tauri dev` (оболочка сама запустит `python -m neoai` из папки `backend`).

Полезные переменные окружения ядра: `NEOAI_DATA_DIR` (папка данных), `NEOAI_LLAMA_SERVER` (свой llama-server), `NEOAI_COMFY_DIR` и `NEOAI_COMFY_PYTHON` (свой ComfyUI), `NEOAI_OLLAMA_URL`.

## Тесты

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest tests                       # модульные и сервисные
# интеграционные — с настоящим llama.cpp:
python tests/make_tiny_gguf.py <llama.cpp>/models/ggml-vocab-llama-bpe.gguf testmodels/tiny-chat.gguf
python tests/make_tiny_gguf.py <llama.cpp>/models/ggml-vocab-llama-bpe.gguf testmodels/tiny-embed.gguf embed
NEOAI_LLAMA_SERVER=/path/to/llama-server NEOAI_TESTMODELS=testmodels python -m pytest tests/test_integration_llama.py
```

Интерфейс: `cd app && npx tsc --noEmit && npx vite build`.

## Структура репозитория

```
backend/            ядро NeoAI Core (Python)
  neoai/            исходный код
  tests/            тесты
  neoai-core.spec   спецификация PyInstaller
app/                интерфейс (React + TS) и оболочка Tauri (src-tauri)
scripts/            build.ps1 — сборка установщика; dev.sh — режим разработки
docs/               документация и скриншоты
.github/workflows/  CI-сборка NeoAI-Setup.exe
```
