$ErrorActionPreference = 'Stop'
try {
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/voice/health' -TimeoutSec 10
    $session = @{ session_id = "voice-smoke-$([guid]::NewGuid())"; enabled = $true } | ConvertTo-Json
    $state = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/v1/voice/session' -ContentType 'application/json' -Body $session -TimeoutSec 10
    if (-not $state.enabled) { throw 'Voice session was not enabled' }
    Write-Output "PASS state=$($state.state) stt=$($health.stt) tts=$($health.tts) wake=$($health.wake_word)"
} catch { Write-Error "FAIL $($_.Exception.Message)"; exit 1 }
