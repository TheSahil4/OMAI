$ErrorActionPreference = "Stop"
try {
    $health = Invoke-RestMethod "http://127.0.0.1:8000/api/v1/rag/health" -TimeoutSec 30
    if ($health.rag_service -ne "READY" -or $health.qdrant -ne "READY" -or `
        $health.embeddings -ne "READY" -or $health.vector_dimension -ne 384) {
        throw "Stage 12 health is degraded."
    }
    Write-Output "PASS rag=$($health.rag_service) qdrant=$($health.qdrant) embeddings=$($health.embeddings) dimension=$($health.vector_dimension) queue=$($health.ingestion_queue)"
    exit 0
} catch { Write-Error "FAIL $($_.Exception.Message)"; exit 1 }
