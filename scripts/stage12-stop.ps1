$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
docker compose -f compose.stage11.yaml stop qdrant
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Output "PASS Qdrant stopped; persistent volume retained"
