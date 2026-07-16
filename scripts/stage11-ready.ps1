param([SecureString]$Neo4jPassword)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
try {
    $version = Invoke-RestMethod "http://127.0.0.1:11434/api/version" -TimeoutSec 5
    if (-not $version.version) { throw "Ollama is not ready." }
    & "$PSScriptRoot\stage11-start.ps1" -Neo4jPassword $Neo4jPassword
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/v1/memory/reconcile" -TimeoutSec 120 | Out-Null
    & "$PSScriptRoot\stage11-health.ps1"
    exit $LASTEXITCODE
} catch {
    Write-Error "FAIL $($_.Exception.Message)"
    exit 1
}
