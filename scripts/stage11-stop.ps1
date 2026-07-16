$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
foreach ($port in 8000, 8003) {
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique |
        ForEach-Object { Stop-Process -Id $_ -ErrorAction Stop }
}
if (Get-Command docker -ErrorAction SilentlyContinue) {
    docker compose -f compose.stage11.yaml down
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
Write-Output "PASS Stage 11 services stopped"
