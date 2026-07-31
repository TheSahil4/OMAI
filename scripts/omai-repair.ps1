param(
    [switch]$RepairTokenAccess
)

$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'OMAILifecycle.psm1') -Force

$status = Get-OMAISupervisorStatus
if ($null -eq $status) {
    if (-not (Test-OMAISupervisorTokenAccess)) {
        if (-not $RepairTokenAccess) {
            Write-Error 'FAIL supervisor token is inaccessible. Re-run with -RepairTokenAccess from the Windows account that should own OMAI.'
            exit 1
        }
        Repair-OMAISupervisorTokenAccess
        Write-Output 'PASS supervisor token access repaired for the current Windows user'
    }
    & (Join-Path $PSScriptRoot 'omai-start.ps1')
    exit $LASTEXITCODE
}

Invoke-OMAISupervisor -Method POST -Path '/control/repair' | Out-Null
$after = Wait-OMAISupervisor -TimeoutSeconds 120
if ($null -eq $after) {
    Write-Error 'FAIL repair did not recover supervisor'
    exit 1
}
Write-Output "PASS supervisor=$($after.supervisor)"
