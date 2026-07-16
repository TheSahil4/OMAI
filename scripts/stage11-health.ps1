param([int]$TimeoutSeconds = 30)

$ErrorActionPreference = "Stop"
try {
    $embedding = Invoke-RestMethod "http://127.0.0.1:8003/health" -TimeoutSec $TimeoutSeconds
    $memory = Invoke-RestMethod "http://127.0.0.1:8000/api/v1/memory/health" -TimeoutSec $TimeoutSeconds
    $expected = $embedding.status -eq "READY" -and $memory.memory_service -eq "READY" -and `
        $memory.mem0 -eq "READY" -and $memory.neo4j -eq "READY" -and `
        $memory.embeddings -eq "READY" -and $memory.persistent_fallback -eq "READY" -and `
        $memory.pending_sync -eq 0
    if (-not $expected) { throw "One or more Stage 11 components are not ready." }
    Write-Output "PASS memory=$($memory.memory_service) mem0=$($memory.mem0) neo4j=$($memory.neo4j) embeddings=$($memory.embeddings) fallback=$($memory.persistent_fallback) pending=$($memory.pending_sync)"
    exit 0
} catch {
    Write-Error "FAIL $($_.Exception.Message)"
    exit 1
}
