$ErrorActionPreference = 'Stop'
try {
    $worker = Invoke-RestMethod -Uri 'http://127.0.0.1:8014/health' -TimeoutSec 10
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/voice/health' -TimeoutSec 10
    if ($worker.worker -ne 'READY' -or $health.voice_service -ne 'READY') { throw 'Voice services are not ready' }
    Write-Output "PASS worker=$($worker.worker) voice=$($health.voice_service) wake=$($health.wake_word) vad=$($health.vad) stt=$($health.stt) tts=$($health.tts) audio=$($health.audio_device)"
} catch { Write-Error "FAIL $($_.Exception.Message)"; exit 1 }
