$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'OMAILifecycle.psm1') -Force

$root = Get-OMAIRoot
$voicePython = Get-OMAIVoicePython
$env:OMAI_BACKEND_PYTHON = Get-OMAIBackendPython
$existing = Get-OMAISupervisorStatus
if ($null -eq $existing) {
    if (-not (Test-OMAISupervisorTokenAccess)) {
        Write-Error 'FAIL supervisor token is inaccessible to the current Windows user. Run .\scripts\omai-repair.ps1 -RepairTokenAccess; the token will not be deleted or displayed.'
        exit 1
    }
    $logDir = Join-Path $root '.data\logs'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    Start-Process -FilePath $voicePython `
        -ArgumentList @('-m','voice_worker.supervisor') `
        -WorkingDirectory $root `
        -RedirectStandardOutput (Join-Path $logDir 'supervisor.stdout.log') `
        -RedirectStandardError (Join-Path $logDir 'supervisor.stderr.log') `
        -WindowStyle Hidden
}

$status = Wait-OMAISupervisor -TimeoutSeconds 180
if ($null -eq $status) {
    Write-Error 'FAIL supervisor did not start'
    exit 1
}

$daemon = $status.services.voice_daemon.status
$backend = $status.services.backend.status
$worker = $status.services.voice_worker.status
Write-Output "PASS supervisor=$($status.supervisor) daemon=$daemon backend=$backend voice_worker=$worker"
Write-Output 'Dashboard: http://127.0.0.1:5173'
Write-Output 'OMAI is supervised locally. The dashboard may be closed after checking status.'
