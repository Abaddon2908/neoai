# Зависимости

Все зависимости бесплатны; платные API не используются.

## Устанавливаются вместе с NeoAI (внутри установщика)

| Компонент | Версия | Лицензия | Назначение |
|---|---|---|---|
| Tauri | 2.x | MIT / Apache-2.0 | настольная оболочка |
| WebView2 (загрузчик встроен) | системный | Microsoft | движок окна |
| React | 18.3.1 | MIT | интерфейс |
| react-markdown / remark-gfm / rehype-highlight / highlight.js | 9.0.1 / 4.0.0 / 7.0.1 / 11.10.0 | MIT / BSD-3 | Markdown и подсветка |
| lucide-react | 0.460.0 | ISC | иконки |
| zustand | 5.0.1 | MIT | состояние интерфейса |
| Inter, JetBrains Mono (локально) | — | OFL-1.1 | шрифты |
| Python (встроен в ядро PyInstaller) | 3.12 | PSF | ядро |
| FastAPI / Starlette / Uvicorn | 0.165.0 / 1.10.0 / 0.55.0 | MIT / BSD | API ядра |
| httpx / websockets / python-multipart | 0.29.0 / 17.4 / 0.0.34 | BSD | сеть |
| nvidia-ml-py | 13.615.71 | BSD | NVML |
| psutil | 7.2.2 | BSD | CPU, RAM, диск |
| numpy / Pillow | 2.5.5 / 13.0.0 | BSD / HPND | вычисления, изображения |
| pypdf / python-docx / openpyxl / PyYAML / beautifulsoup4 | 7.2.0 / 1.2.0 / 3.1.5 / 6.0.4 / 4.15.0 | BSD / MIT | документы, веб |
| onnxruntime | 1.32.0 | MIT | удаление фона |
| faster-whisper (CTranslate2) | 1.2.1 | MIT | распознавание речи |
| piper-tts | 1.8.0 | MIT (GPL-компоненты espeak-ng) | синтез речи |
| 7-Zip (7zr.exe) | актуальная | LGPL | распаковка ComfyUI |

Точные версии Python-пакетов — `backend/requirements.txt`, npm — `app/package-lock.json`, Rust — `app/src-tauri/Cargo.lock`.

## Скачиваются мастером первого запуска (после подтверждения)

| Компонент | Источник | Выбор сборки |
|---|---|---|
| llama.cpp (llama-server) | github.com/ggml-org/llama.cpp, релизы | CUDA 13.x / 12.8+ / 12.4, Vulkan или CPU — по GPU и драйверу |
| ComfyUI portable (Python + PyTorch CUDA) | github.com/comfyanonymous/ComfyUI, релизы | основная сборка (cu128+) или cu126 для старого драйвера |
| Модели | huggingface.co (официальные репозитории и проверенные конвертации: Qwen, ggml-org, bartowski, stabilityai, Comfy-Org, Systran, rhasspy) | по уровню оборудования |

## Для разработчика (только для сборки)

Python 3.12, Node.js 22, Rust stable, Visual Studio Build Tools (C++), PyInstaller 6.22, pytest, gguf (генерация тестовой модели), onnx (тестовая модель фона).
