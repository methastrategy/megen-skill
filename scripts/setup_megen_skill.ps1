# 1-Command Windows Setup for megen-skill Local Studio Engine (meAnima Full HD 1080p + Thai TTS + SFX/BGM)
# Usage: powershell -ExecutionPolicy Bypass -File .\setup_megen_skill.ps1

$ErrorActionPreference = 'Stop'

Write-Host "=== megen-skill Local Studio Bootstrap ===" -ForegroundColor Cyan

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error "Python 3.10+ not found on PATH. Install Python from https://www.python.org/downloads/ first."
    exit 1
}

$pyVer = python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
Write-Host "Detected Python $pyVer"

Write-Host "[1/3] Installing Python media packages (edge-tts, playwright, imageio-ffmpeg, numpy, scipy)..." -ForegroundColor Yellow
python -m pip install --upgrade pip
python -m pip install edge-tts playwright imageio-ffmpeg numpy scipy

Write-Host "[2/3] Installing Playwright Chromium binary for deterministic WebGL rendering..." -ForegroundColor Yellow
python -m playwright install chromium

Write-Host "[3/3] Verifying environment..." -ForegroundColor Yellow
python -c "import importlib.util as u; mods=['edge_tts','playwright','imageio_ffmpeg','numpy','scipy']; missing=[m for m in mods if not u.find_spec(m)]; print('OK:' if not missing else 'MISSING:', mods if not missing else missing); raise SystemExit(1 if missing else 0)"

Write-Host ""
Write-Host "Setup complete! Start meAnima Studio with:" -ForegroundColor Green
Write-Host "  python `"$PSScriptRoot\studio_server.py`" --init-demo .\my-episode"
Write-Host "  python `"$PSScriptRoot\studio_server.py`" --project-dir .\my-episode --port 4173"
Write-Host "Or from the meMotion repo: npm run studio:live"
