$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'OMAILifecycle.psm1') -Force

$errors = Test-OMAIInstallation
if ($errors.Count -gt 0) {
    $errors | ForEach-Object { Write-Error $_ }
    exit 1
}

$taskName = Get-OMAITaskName
$scriptPath = Join-Path $PSScriptRoot 'omai-start.ps1'
$pwsh = (Get-Command pwsh -ErrorAction SilentlyContinue).Source
if ([string]::IsNullOrWhiteSpace($pwsh)) {
    $pwsh = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
}

$action = New-ScheduledTaskAction -Execute $pwsh -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$scriptPath`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Description 'Start OMAI local voice supervisor after user logon.' -Force | Out-Null

& (Join-Path $PSScriptRoot 'omai-start.ps1')
$registered = Get-ScheduledTask -TaskName $taskName -ErrorAction Stop
Write-Output "PASS autostart=$($registered.TaskName)"
