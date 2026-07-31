$ErrorActionPreference = 'Continue'
Write-Output '=== Voice worker ==='
try { Invoke-RestMethod 'http://127.0.0.1:8014/health' -TimeoutSec 5 | ConvertTo-Json -Depth 5 } catch { Write-Output "UNAVAILABLE $($_.Exception.Message)" }
Write-Output '=== Backend voice ==='
try { Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/voice/health' -TimeoutSec 5 | ConvertTo-Json -Depth 5 } catch { Write-Output "UNAVAILABLE $($_.Exception.Message)" }
Write-Output '=== Worker errors ==='
Get-Content (Join-Path $env:TEMP 'omai-voice-worker.stderr.log') -Tail 20 -ErrorAction SilentlyContinue
Write-Output '=== Backend errors ==='
Get-Content (Join-Path $env:TEMP 'omai-backend.stderr.log') -Tail 20 -ErrorAction SilentlyContinue
