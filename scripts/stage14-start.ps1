$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$voicePython = Resolve-Path '.venv-voice\Scripts\python.exe' -ErrorAction Stop
$existing = Get-NetTCPConnection -LocalPort 8014 -State Listen -ErrorAction SilentlyContinue
if (-not $existing) {
    $env:VOICE_STT_MODEL = (Resolve-Path '.models\voice\faster-whisper\small').Path
    $env:VOICE_STT_CACHE_DIR = (Resolve-Path '.models\voice\faster-whisper').Path
    $env:VOICE_TTS_CACHE_DIR = (Resolve-Path '.models\voice\kokoro').Path
    $env:VOICE_WAKEWORD_MODEL = (Resolve-Path '.models\voice\wakeword\hey_livekit.onnx').Path
    $env:HF_HOME = $env:VOICE_TTS_CACHE_DIR
    $env:HF_HUB_OFFLINE = '1'
    $env:HF_HUB_DISABLE_TELEMETRY = '1'
    Start-Process -FilePath $voicePython -ArgumentList @('-m','uvicorn','voice_worker.app:app','--host','127.0.0.1','--port','8014') -WorkingDirectory $root -RedirectStandardOutput (Join-Path $env:TEMP 'omai-voice-worker.stdout.log') -RedirectStandardError (Join-Path $env:TEMP 'omai-voice-worker.stderr.log') -WindowStyle Hidden
}
$deadline = (Get-Date).AddSeconds(60)
do {
    Start-Sleep -Seconds 2
    try { $worker = Invoke-RestMethod 'http://127.0.0.1:8014/health' -TimeoutSec 3 } catch { $worker = $null }
} until ($worker -or (Get-Date) -gt $deadline)
if (-not $worker -or $worker.stt -eq 'MISSING' -or $worker.tts -eq 'MISSING') { throw 'Voice worker model artifacts are missing' }
$warmup = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8014/warmup' -TimeoutSec 300
if ($warmup.status -ne 'READY') { throw 'Voice worker warm-up failed' }
$worker = Invoke-RestMethod 'http://127.0.0.1:8014/health' -TimeoutSec 10
if ($worker.stt -ne 'READY' -or $worker.tts -ne 'READY' -or $worker.vad -ne 'READY' -or $worker.wake_word -ne 'READY') {
    throw 'Voice worker models did not reach loaded readiness'
}
Write-Output "PASS worker=$($worker.worker) wake=$($worker.wake_word) vad=$($worker.vad) stt=$($worker.stt) tts=$($worker.tts)"
Write-Output 'Dashboard: http://127.0.0.1:5173'
Write-Output 'Open the dashboard and click Enable Always Listening.'
