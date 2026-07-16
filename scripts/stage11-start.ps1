param([SecureString]$Neo4jPassword, [int]$TimeoutSeconds = 180)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw "Docker CLI is not installed." }
docker info *> $null
if ($LASTEXITCODE -ne 0) { throw "Docker Desktop engine is not running." }

if ($Neo4jPassword) {
    $credential = [System.Net.NetworkCredential]::new("", $Neo4jPassword)
    $env:NEO4J_PASSWORD = $credential.Password
    $env:MEMORY_NEO4J_PASSWORD = $credential.Password
}

docker compose -f compose.stage11.yaml config --quiet
if ($LASTEXITCODE -ne 0) { throw "Neo4j Compose configuration is invalid or NEO4J_PASSWORD is missing." }
docker compose -f compose.stage11.yaml up -d neo4j
if ($LASTEXITCODE -ne 0) { throw "Neo4j failed to start." }

$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) { $uv = "$env:USERPROFILE\.local\bin\uv.exe" }
if (-not (Test-Path -LiteralPath $uv)) { throw "uv is not installed." }

function Start-OMAIService([int]$Port, [string]$App, [string]$LogName) {
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { return }
    $stdout = Join-Path $env:TEMP "$LogName.stdout.log"
    $stderr = Join-Path $env:TEMP "$LogName.stderr.log"
    Start-Process -FilePath $uv -WorkingDirectory $root -WindowStyle Hidden `
        -ArgumentList @("tool", "run", "poetry", "run", "uvicorn", $App, "--host", "127.0.0.1", "--port", "$Port") `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr | Out-Null
}

Start-OMAIService 8003 "app.backend.embedding.main:app" "omai-embedding"
Start-OMAIService 8000 "app.backend.main:app" "omai-backend"

$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
do {
    try {
        $embedding = Invoke-RestMethod "http://127.0.0.1:8003/health" -TimeoutSec 3
        $memory = Invoke-RestMethod "http://127.0.0.1:8000/api/v1/memory/health" -TimeoutSec 5
        if ($embedding.status -eq "READY" -and $memory.memory_service -eq "READY") {
            Write-Output "PASS Stage 11 services started"
            exit 0
        }
    } catch { }
    Start-Sleep -Seconds 2
} while ((Get-Date) -lt $deadline)
Write-Error "FAIL Stage 11 services did not become ready within $TimeoutSeconds seconds."
exit 1
