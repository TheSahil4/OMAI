$ErrorActionPreference = 'Stop'
try {
    $cancel = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/v1/voice/cancel' -TimeoutSec 10
    $session = @{ session_id = 'local-voice'; enabled = $false } | ConvertTo-Json
    $state = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/v1/voice/session' -ContentType 'application/json' -Body $session -TimeoutSec 10
    $connection = Get-NetTCPConnection -LocalPort 8014 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($connection) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($connection.OwningProcess)"
        if ($process.CommandLine -like '*voice_worker.app:app*') { Stop-Process -Id $connection.OwningProcess -Force }
    }
    Write-Output "PASS cancelled=$($cancel.cancelled) state=$($state.state)"
} catch { Write-Error "FAIL $($_.Exception.Message)"; exit 1 }
