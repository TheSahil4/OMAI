$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'OMAILifecycle.psm1') -Force

$taskName = Get-OMAITaskName
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($null -ne $task) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
}
Write-Output "PASS autostart removed: $taskName"
