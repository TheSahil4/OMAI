$ErrorActionPreference = 'Stop'
try {
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/prompts/health' -TimeoutSec 10
    if ($health.prompt_service -ne 'READY' -or $health.prompt_registry -ne 'READY') { throw 'Prompt service is not ready' }
    Write-Output "PASS prompts=$($health.prompt_service) registry=$($health.prompt_registry) schema=$($health.schema_validation) observability=$($health.observability)"
} catch { Write-Error "FAIL $($_.Exception.Message)"; exit 1 }
