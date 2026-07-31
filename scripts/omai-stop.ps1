$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'OMAILifecycle.psm1') -Force

$status = Get-OMAISupervisorStatus
if ($null -eq $status) {
    Write-Output 'PASS supervisor already stopped'
    exit 0
}

try {
    Invoke-OMAISupervisor -Method POST -Path '/control/shutdown' | Out-Null
    Start-Sleep -Seconds 2
}
catch {
    Stop-OMAIRecordedSupervisor | Out-Null
}

Write-Output 'PASS OMAI supervisor shutdown requested'
