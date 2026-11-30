# Автоматическая сборка NeoAI-Setup.exe на Windows 10/11.
# Требуется однократно (только разработчику, не пользователю): Python 3.12, Node.js 22, Rust (rustup), Visual Studio Build Tools (C++).
# Запуск:  powershell -ExecutionPolicy Bypass -File scripts\build.ps1  [-SkipTests]
param([switch]$SkipTests)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Step($t) { Write-Host "`n=== $t ===" -ForegroundColor Red }
function Need($cmd, $hint) { if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { throw "Не найдено: $cmd. $hint" } }

Need python "Установите Python 3.12 с python.org"
Need npm "Установите Node.js 22 LTS"
Need cargo "Установите Rust: https://rustup.rs"

Step "Виртуальное окружение Python"
if (-not (Test-Path .venv)) { python -m venv .venv }
& .venv\Scripts\python.exe -m pip install --upgrade pip | Out-Null
& .venv\Scripts\pip.exe install -r backend\requirements-dev.txt

if (-not $SkipTests) {
  Step "Тесты ядра"
  Push-Location backend
  & ..\.venv\Scripts\python.exe -m pytest -q tests
  if ($LASTEXITCODE -ne 0) { throw "Тесты не пройдены" }
  Pop-Location
}

Step "Сборка NeoAI Core"
Push-Location backend
& ..\.venv\Scripts\pyinstaller.exe neoai-core.spec --noconfirm --distpath ..\dist-core
Pop-Location

Step "7-Zip для распаковки ComfyUI"
New-Item -ItemType Directory -Force dist-core\tools | Out-Null
if (-not (Test-Path dist-core\tools\7zr.exe)) { Invoke-WebRequest https://www.7-zip.org/a/7zr.exe -OutFile dist-core\tools\7zr.exe }

Step "Интерфейс и установщик"
Push-Location app
npm ci
npx tauri build
Pop-Location

Step "Готово"
New-Item -ItemType Directory -Force release | Out-Null
$exe = Get-ChildItem app\src-tauri\target\release\bundle\nsis -Filter *.exe | Select-Object -First 1
Copy-Item $exe.FullName release\NeoAI-Setup.exe -Force
$hash = (Get-FileHash release\NeoAI-Setup.exe -Algorithm SHA256).Hash
Write-Host "release\NeoAI-Setup.exe  SHA256: $hash" -ForegroundColor Green
