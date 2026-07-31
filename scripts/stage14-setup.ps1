$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
if (-not (Test-Path $python)) {
    winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements --silent
}
if (-not (Test-Path $python)) { throw 'Python 3.12 installation is unavailable' }
if (-not (Test-Path '.venv-voice\Scripts\python.exe')) { & $python -m venv .venv-voice }
$voicePython = Resolve-Path '.venv-voice\Scripts\python.exe'
$env:HF_HOME = Join-Path $root '.models\voice\kokoro'
$env:HF_HUB_DISABLE_TELEMETRY = '1'
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = '1'
& $voicePython -m pip install --retries 8 --timeout 120 -r requirements-voice.txt
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $voicePython -m voice_worker.setup_models
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Output 'PASS Python 3.12 voice environment and models verified'
