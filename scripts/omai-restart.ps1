$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'omai-stop.ps1')
Start-Sleep -Seconds 2
& (Join-Path $PSScriptRoot 'omai-start.ps1')
