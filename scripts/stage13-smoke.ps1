$ErrorActionPreference = 'Stop'
try {
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/prompts/health' -TimeoutSec 10
    $versions = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/prompts/agent.planner' -TimeoutSec 10
    if ($versions.Count -lt 1 -or $health.schema_validation -ne 'READY') { throw 'Managed planner prompt unavailable' }
    Write-Output "PASS planner_version=$($versions[-1].version) schema=$($health.schema_validation) traces=$($health.trace_count)"
} catch { Write-Error "FAIL $($_.Exception.Message)"; exit 1 }
