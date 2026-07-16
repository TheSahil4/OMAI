param([string]$UserId = "stage11-smoke-user", [string]$SessionId = "stage11-smoke-session")

$ErrorActionPreference = "Stop"
try {
    $content = "Stage 11 persistence smoke $([guid]::NewGuid())"
    $body = @{ user_id=$UserId; session_id=$SessionId; memory_type="task"; content=$content; entities=@("stage11", "persistence") } | ConvertTo-Json -Depth 10
    $written = Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/v1/memory" -ContentType "application/json" -Body $body
    docker restart omai-neo4j *> $null
    if ($LASTEXITCODE -ne 0) { throw "Neo4j restart failed." }
    $deadline = (Get-Date).AddSeconds(120)
    do {
        try {
            $health = Invoke-RestMethod "http://127.0.0.1:8000/api/v1/memory/health" -TimeoutSec 5
            if ($health.neo4j -eq "READY") { break }
        } catch { }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    $read = Invoke-RestMethod "http://127.0.0.1:8000/api/v1/memory/session/$SessionId`?user_id=$UserId"
    if (-not ($read | Where-Object memory_id -eq $written.memory_id)) { throw "Persisted memory was not found after restart." }
    Write-Output "PASS memory_id=$($written.memory_id)"
    exit 0
} catch {
    Write-Error "FAIL $($_.Exception.Message)"
    exit 1
}
