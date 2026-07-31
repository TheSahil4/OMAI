$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'OMAILifecycle.psm1') -Force

$status = Get-OMAISupervisorStatus
if ($null -eq $status) {
    Write-Output 'FAIL supervisor=UNAVAILABLE'
    exit 1
}

$status | ConvertTo-Json -Depth 8
if ($status.supervisor -ne 'READY') { exit 2 }
