[CmdletBinding()]
param([Parameter(Mandatory=$true)][ValidateSet('Prepare','Restore')][string]$Mode)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$script:TaskName = 'WinBox-SID-RestoreDefender'
$script:TaskOwner = 'WinBox SID temporary Defender protection guard v1'

# 查询本功能的恢复任务，不覆盖其他应用的同名任务。
function Get-GuardTask {
    $tasks = @(Get-ScheduledTask -TaskPath '\' -ErrorAction Stop |
        Where-Object { $_.TaskName -eq $script:TaskName })
    if ($tasks.Count -gt 0) {
        if ($tasks[0].Description -ne $script:TaskOwner) {
            throw 'Recovery task name is already owned by another application.'
        }
        return $tasks[0]
    }
}

# 修改工具运行时禁止重复开始或提前恢复保护。
function Assert-SidToolIdle {
    if (@(Get-Process -ErrorAction Stop | Where-Object { $_.ProcessName -like 'sidchg*' }).Count -gt 0) {
        throw 'SIDCHG is still running. Wait for its automatic shutdown or reboot.'
    }
}

# 只恢复本功能关闭的保护，核实成功后才删除恢复任务。
function Restore-Guard {
    $task = Get-GuardTask
    if ($null -eq $task) { Write-Output '[defender] No protection changes to restore.'; return }
    Assert-SidToolIdle
    Set-MpPreference -DisableRealtimeMonitoring $false -ErrorAction Stop
    if (-not (Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled -or
        (Get-MpPreference -ErrorAction Stop).DisableRealtimeMonitoring) {
        throw 'Defender restoration could not be verified. Recovery task retained.'
    }
    Unregister-ScheduledTask -TaskPath '\' -TaskName $script:TaskName -Confirm:$false -ErrorAction Stop
    Write-Output '[defender] Real-time protection restored and verified.'
}

# 固定恢复命令保存在系统任务中，不依赖用户目录或临时脚本。
function Get-RestoreCommand {
    return @'
$ErrorActionPreference = 'Stop'
try {
    if (@(Get-Process -ErrorAction Stop | Where-Object { $_.ProcessName -like 'sidchg*' }).Count -gt 0) {
        throw 'SIDCHG is still running; protection restoration deferred.'
    }
    Set-MpPreference -DisableRealtimeMonitoring $false -ErrorAction Stop
    if (-not (Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled -or
        (Get-MpPreference -ErrorAction Stop).DisableRealtimeMonitoring) {
        throw 'Defender restoration has not been verified.'
    }
    Unregister-ScheduledTask -TaskPath '\' -TaskName 'WinBox-SID-RestoreDefender' -Confirm:$false -ErrorAction Stop
    exit 0
} catch {
    Write-Error $_ -ErrorAction Continue
    exit 1
}
'@
}

# 先登记恢复任务，再关闭并核实实时保护；不绕过防篡改保护。
function Prepare-Guard {
    Assert-SidToolIdle
    if ($null -ne (Get-GuardTask)) { Restore-Guard }
    $status = Get-MpComputerStatus -ErrorAction Stop
    $preference = Get-MpPreference -ErrorAction Stop
    if (-not $status.RealTimeProtectionEnabled) {
        Write-Output '[defender] Protection already off; original configuration left unchanged.'
        return
    }
    if ($preference.DisableRealtimeMonitoring) { throw 'Defender protection state is inconsistent. No changes made.' }
    if ($status.PSObject.Properties['IsTamperProtected'] -and $status.IsTamperProtected) {
        throw 'Tamper protection is enabled. Use Windows Security settings manually.'
    }
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes((Get-RestoreCommand)))
    $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $action = New-ScheduledTaskAction -Execute $powershell -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand ' + $encoded)
    $triggers = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -AtLogOn))
    $principal = New-ScheduledTaskPrincipal -UserId 'S-1-5-18' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 3)
    Register-ScheduledTask -TaskPath '\' -TaskName $script:TaskName -Description $script:TaskOwner -Action $action -Trigger $triggers -Principal $principal -Settings $settings -ErrorAction Stop | Out-Null
    if ($null -eq (Get-GuardTask)) { throw 'Recovery task registration could not be verified.' }
    try {
        Set-MpPreference -DisableRealtimeMonitoring $true -ErrorAction Stop
        if ((Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled -or
            -not (Get-MpPreference -ErrorAction Stop).DisableRealtimeMonitoring) {
            throw 'Protection is still enabled. Policy or tamper protection may have blocked the change.'
        }
        Write-Output '[defender] Protection temporarily disabled and verified. Restoration scheduled at startup/logon.'
    } catch {
        $originalError = $_
        try { Restore-Guard } catch { Write-Output ('[defender] Rollback failed; recovery task retained: ' + $_.Exception.Message) }
        throw $originalError
    }
}

try {
    if ($Mode -eq 'Prepare') { Prepare-Guard } else { Restore-Guard }
    exit 0
} catch {
    Write-Output ('[defender] ERROR: ' + $_.Exception.Message)
    exit 1
}
