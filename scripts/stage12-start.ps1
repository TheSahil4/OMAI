$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw "Docker is not installed." }
docker info *> $null
if ($LASTEXITCODE -ne 0) { throw "Docker engine is not running." }
docker compose -f compose.stage11.yaml up -d qdrant
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$deadline = (Get-Date).AddSeconds(120)
do {
    try {
        $health = Invoke-RestMethod "http://127.0.0.1:8000/api/v1/rag/health" -TimeoutSec 5
        if ($health.rag_service -eq "READY") { Write-Output "PASS Stage 12 ready"; exit 0 }
    } catch { }
    Start-Sleep -Seconds 2
} while ((Get-Date) -lt $deadline)
Write-Error "FAIL Stage 12 did not become ready. Restart the backend if it predates Stage 12."
exit 1
