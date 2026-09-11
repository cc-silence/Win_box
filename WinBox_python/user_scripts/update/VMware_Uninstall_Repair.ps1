[CmdletBinding()]
param(
    [ValidateSet('Diagnose', 'ForceCleanup')]
    [string]$Mode = 'Diagnose',
    [switch]$ConfirmForceCleanup
)

$ErrorActionPreference = 'Stop'
$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$workspace = Join-Path $env:LOCALAPPDATA "WinBox\vmware-uninstall-repair\$timestamp"
New-Item -ItemType Directory -Path $workspace -Force | Out-Null
$diagnosticDir = Join-Path ([IO.Path]::GetTempPath()) ("WinBox\diagnostics\vmware-repair-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $diagnosticDir -Force | Out-Null
$logPath = Join-Path $diagnosticDir 'VMware-uninstall-repair.log'

function Write-Log {
    param([string]$Message)
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Message"
    $line | Tee-Object -FilePath $logPath -Append
}

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Stop-InstallFolderProcesses {
    param([string[]]$Paths)

    for ($attempt = 1; $attempt -le 15; $attempt++) {
        $running = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            $exePath = [string]$_.ExecutablePath
            $exePath -and ($Paths | Where-Object { $exePath.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) })
        })
        if ($running.Count -eq 0) {
            return $true
        }
        foreach ($process in $running) {
            Write-Log "Stopping locked VMware process: $($process.Name) ($($process.ProcessId))"
            & taskkill.exe /PID $process.ProcessId /T /F | Out-File -FilePath $logPath -Append -Encoding utf8
        }
        Start-Sleep -Seconds 2
    }
    return $false
}

function Move-InstallFolderWithRetry {
    param([string]$Path)

    $backupPath = "$Path.WinBox-backup-$timestamp"
    for ($attempt = 1; $attempt -le 15; $attempt++) {
        try {
            Write-Log "Renaming install folder (attempt $attempt): $Path -> $backupPath"
            Move-Item -LiteralPath $Path -Destination $backupPath -ErrorAction Stop
            return
        } catch {
            Write-Log "Install folder is still locked: $Path | $($_.Exception.Message)"
            Stop-InstallFolderProcesses -Paths @($Path)
            Start-Sleep -Seconds 2
        }
    }
    throw "Unable to rename locked VMware install folder after 30 seconds: $Path"
}

$installPaths = @(
    'C:\Program Files\VMware\VMware Workstation',
    'C:\Program Files (x86)\VMware\VMware Workstation'
) | Where-Object { Test-Path -LiteralPath $_ }
$processes = Get-Process -ErrorAction SilentlyContinue | Where-Object {
    $_.ProcessName -match '^(vmware|vmware-authd|vmware-vmx|vmware-hostd|vmnat|vmnetdhcp|vmware-usbarbitrator64)$'
}
$services = Get-Service -ErrorAction SilentlyContinue | Where-Object {
    $_.Name -match '^(VMAuthdService|VMnetDHCP|VMnetNat|VMUSBArbService)$'
}
$adapters = @()
if (Get-Command Get-PnpDevice -ErrorAction SilentlyContinue) {
    $adapters = Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object {
        $_.Class -eq 'Net' -and $_.FriendlyName -match '(?i)VMware.*(VMnet|Virtual Ethernet)'
    }
}

Write-Log "Workspace: $workspace"
Write-Log "VMware folders: $($installPaths -join '; ')"
Write-Log "VMware processes: $($processes.Count)"
Write-Log "VMware services: $($services.Count)"
Write-Log "VMware VMnet adapters: $($adapters.Count)"

if ($Mode -eq 'Diagnose') {
    Write-Log 'Diagnosis finished. No resources were changed.'
    exit 0
}

if (-not $ConfirmForceCleanup -or -not (Test-Administrator)) {
    Write-Log 'Force cleanup requires administrator permission and explicit confirmation.'
    exit 1
}

foreach ($process in $processes) {
    Write-Log "Stopping process: $($process.ProcessName) ($($process.Id))"
    Stop-Process -Id $process.Id -Force -ErrorAction Continue
}
foreach ($service in $services) {
    Write-Log "Stopping service: $($service.Name)"
    Stop-Service -Name $service.Name -Force -ErrorAction Continue
    & sc.exe delete $service.Name | Out-File -FilePath $logPath -Append -Encoding utf8
}
Start-Sleep -Seconds 2
Stop-InstallFolderProcesses -Paths $installPaths | Out-Null
foreach ($adapter in $adapters) {
    Write-Log "Removing VMnet adapter: $($adapter.FriendlyName)"
    & pnputil.exe /remove-device $adapter.InstanceId | Out-File -FilePath $logPath -Append -Encoding utf8
}
foreach ($path in $installPaths) {
    Move-InstallFolderWithRetry -Path $path
}
Write-Log 'Cleanup completed. VMware install folders were renamed as backups; user virtual machines were not touched.'
exit 0
