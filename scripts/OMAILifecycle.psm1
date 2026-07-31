Set-StrictMode -Version Latest

$script:SupervisorUri = 'http://127.0.0.1:8016'
$script:TaskName = 'OMAI-Voice-Assistant'

function Get-OMAIRoot {
    return (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
}

function Get-OMAITaskName {
    return $script:TaskName
}

function Get-OMAIVoicePython {
    $path = Join-Path (Get-OMAIRoot) '.venv-voice\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw 'Python 3.12 voice environment is missing. Run scripts/stage14-setup.ps1.'
    }
    return (Resolve-Path -LiteralPath $path).Path
}

function Get-OMAIBackendPython {
    $root = Get-OMAIRoot
    $cache = Join-Path $root '.data\lifecycle\backend-python.txt'
    if (Test-Path -LiteralPath $cache -PathType Leaf) {
        $cached = (Get-Content -Raw -LiteralPath $cache).Trim()
        if (-not [string]::IsNullOrWhiteSpace($cached) -and (Test-Path -LiteralPath $cached -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $cached).Path
        }
    }

    $uv = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if (-not (Test-Path -LiteralPath $uv -PathType Leaf)) {
        throw 'uv is unavailable and backend Python could not be resolved.'
    }
    $envPath = (& $uv tool run poetry env info -p 2>$null | Select-Object -First 1).Trim()
    if ([string]::IsNullOrWhiteSpace($envPath)) {
        throw 'Poetry environment path could not be resolved.'
    }
    $python = Join-Path $envPath 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw "Backend Python is missing: $python"
    }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $cache) | Out-Null
    Set-Content -LiteralPath $cache -Value $python -Encoding UTF8
    return (Resolve-Path -LiteralPath $python).Path
}

function Get-OMAISupervisorToken {
    $path = Join-Path (Get-OMAIRoot) '.data\lifecycle\supervisor.token'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        return $null
    }
    return (Get-Content -Raw -LiteralPath $path).Trim()
}

function Test-OMAISupervisorTokenAccess {
    $path = Join-Path (Get-OMAIRoot) '.data\lifecycle\supervisor.token'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        return $true
    }
    try {
        $null = Get-Content -Raw -LiteralPath $path -ErrorAction Stop
        return $true
    }
    catch {
        return $false
    }
}

function Repair-OMAISupervisorTokenAccess {
    $path = Join-Path (Get-OMAIRoot) '.data\lifecycle\supervisor.token'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        return
    }
    if ($null -ne (Get-OMAISupervisorStatus)) {
        throw 'Refusing to change the supervisor token ACL while the supervisor is running.'
    }
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $result = & icacls.exe $path '/grant:r' "${identity}:(R,W)" 2>&1
    if ($LASTEXITCODE -ne 0 -or -not (Test-OMAISupervisorTokenAccess)) {
        throw "Unable to grant the current user access to the supervisor token. Run this exact repair from an elevated terminal if required: .\scripts\omai-repair.ps1 -RepairTokenAccess"
    }
}

function Invoke-OMAISupervisor {
    param(
        [Parameter(Mandatory)]
        [ValidateSet('GET', 'POST')]
        [string]$Method,
        [Parameter(Mandatory)]
        [string]$Path,
        [int]$TimeoutSeconds = 5
    )
    $parameters = @{
        Method = $Method
        Uri = "$script:SupervisorUri$Path"
        TimeoutSec = $TimeoutSeconds
    }
    if ($Method -eq 'POST') {
        $token = Get-OMAISupervisorToken
        if ([string]::IsNullOrWhiteSpace($token)) {
            throw 'Supervisor control token is unavailable.'
        }
        $parameters.Headers = @{ 'X-OMAI-Supervisor-Token' = $token }
    }
    return Invoke-RestMethod @parameters
}

function Get-OMAISupervisorStatus {
    try {
        return Invoke-OMAISupervisor -Method GET -Path '/health/status'
    }
    catch {
        return $null
    }
}

function Wait-OMAISupervisor {
    param(
        [int]$TimeoutSeconds = 120,
        [switch]$RequireReady
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        $status = Get-OMAISupervisorStatus
        if ($null -ne $status -and ((-not $RequireReady) -or $status.supervisor -eq 'READY')) {
            return $status
        }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    return $null
}

function Test-OMAIEndpoint {
    param(
        [Parameter(Mandatory)]
        [string]$Uri,
        [int]$TimeoutSeconds = 3
    )
    try {
        Invoke-RestMethod -Uri $Uri -TimeoutSec $TimeoutSeconds | Out-Null
        return $true
    }
    catch {
        return $false
    }
}

function Test-OMAIInstallation {
    $root = Get-OMAIRoot
    $errors = [System.Collections.Generic.List[string]]::new()
    try {
        $voicePython = Get-OMAIVoicePython
        $backendPython = Get-OMAIBackendPython
        $env:OMAI_BACKEND_PYTHON = $backendPython
        $result = & $voicePython -m voice_worker.supervisor --check 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0) {
            $errors.Add("Supervisor validation failed: $($result.Trim())")
        }
    }
    catch {
        $errors.Add($_.Exception.Message)
    }
    foreach ($relativePath in @(
        '.models\voice\wakeword\hey_livekit.onnx',
        '.models\voice\faster-whisper\small\model.bin'
    )) {
        if (-not (Test-Path -LiteralPath (Join-Path $root $relativePath) -PathType Leaf)) {
            $errors.Add("Missing model artifact: $relativePath")
        }
    }
    $kokoro = Get-ChildItem -LiteralPath (Join-Path $root '.models\voice\kokoro') -Filter '*.pth' -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $kokoro) {
        $errors.Add('Missing Kokoro model artifact.')
    }
    return $errors.ToArray()
}

function Get-OMAIMicrophonePermission {
    $path = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone'
    try {
        $value = Get-ItemPropertyValue -LiteralPath $path -Name 'Value' -ErrorAction Stop
        if ($value -eq 'Deny') { return 'DENIED' }
        if ($value -eq 'Allow') { return 'ALLOWED' }
    }
    catch {
        return 'UNKNOWN'
    }
    return 'UNKNOWN'
}

function Get-OMAIRecordedSupervisorPid {
    $path = Join-Path (Get-OMAIRoot) '.data\lifecycle\supervisor.pid'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
    $parsed = 0
    if ([int]::TryParse((Get-Content -Raw -LiteralPath $path).Trim(), [ref]$parsed)) {
        return $parsed
    }
    return $null
}

function Stop-OMAIRecordedSupervisor {
    $pidValue = Get-OMAIRecordedSupervisorPid
    if ($null -eq $pidValue) { return $false }
    $voicePython = Get-OMAIVoicePython
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$pidValue" -ErrorAction SilentlyContinue
    if ($null -eq $process) { return $false }
    $expectedExecutable = [IO.Path]::GetFullPath($voicePython)
    $actualExecutable = if ($null -ne $process.ExecutablePath) { [IO.Path]::GetFullPath([string]$process.ExecutablePath) } else { '' }
    $commandLine = [string]$process.CommandLine
    if ($actualExecutable -ne $expectedExecutable -or $commandLine -notmatch 'voice_worker\.supervisor') {
        throw "Refusing to stop PID $pidValue because it is not the recorded OMAI supervisor."
    }
    Stop-Process -Id $pidValue -Force
    return $true
}

Export-ModuleMember -Function @(
    'Get-OMAIRoot',
    'Get-OMAITaskName',
    'Get-OMAIVoicePython',
    'Get-OMAIBackendPython',
    'Get-OMAISupervisorStatus',
    'Get-OMAIMicrophonePermission',
    'Test-OMAISupervisorTokenAccess',
    'Repair-OMAISupervisorTokenAccess',
    'Invoke-OMAISupervisor',
    'Wait-OMAISupervisor',
    'Test-OMAIEndpoint',
    'Test-OMAIInstallation',
    'Stop-OMAIRecordedSupervisor'
)
