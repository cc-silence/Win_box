param([switch]$Resume)

$ErrorActionPreference = 'Stop'

function Write-SidLog {
    param([string]$Message)
    $safe = $Message -replace '(?i)/KEY:\S+', '/KEY:[REDACTED]'
    $safe = $safe.Replace('34D6g-4gTZk-voWtk-LZ', '[REDACTED]')
    $line = '[{0}] [{1}] {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $script:Stage, $safe
    # 先显示原始信息，日志故障不能覆盖原始异常。
    Write-Host $line
    try {
        [IO.File]::AppendAllText($script:LogPath, $line + [Environment]::NewLine, [Text.Encoding]::UTF8)
    } catch {
        $script:LogWriteFailed = $true
        # BAT 入口会将标准错误写入备用日志。
        [Console]::Error.WriteLine('LOG WRITE FAILED: ' + $_.Exception.Message)
        [Console]::Error.WriteLine($line)
    }
}

function Get-SidSnapshot {
    # 从本地账户读取机器 SID，不使用登录用户或已加载的域账户。
    $os = Get-WmiObject Win32_OperatingSystem -ErrorAction Stop
    if (-not $os.LastBootUpTime -or -not $os.Version) { throw 'Incomplete Windows boot/version information; no changes performed.' }
    if ([int]$os.ProductType -eq 2) { throw 'Domain controllers are not supported by this script.' }
    $prefixes = @(Get-WmiObject Win32_UserAccount -Filter 'LocalAccount=True' -ErrorAction Stop |
        ForEach-Object {
            if ($_.SID -match '^(S-1-5-21-\d+-\d+-\d+)-\d+$') { $matches[1] }
        } | Select-Object -Unique)
    if ($prefixes.Count -ne 1) { throw 'Cannot determine one unambiguous local machine SID.' }
    return @{ Sid = $prefixes[0]; Boot = [string]$os.LastBootUpTime; Version = [string]$os.Version }
}

function Save-SidState {
    # 先写临时文件再替换，中断时保留上一份完整状态。
    $temp = $script:StatePath + '.tmp'
    $script:State | Export-Clixml -LiteralPath $temp -Encoding UTF8
    if (Test-Path -LiteralPath $script:StatePath) {
        [IO.File]::Replace($temp, $script:StatePath, ($script:StatePath + '.previous'))
    } else { [IO.File]::Move($temp, $script:StatePath) }
}

function Set-SidDateResume {
    param([bool]$Enabled)
    # 仅管理本脚本的恢复入口，不改自动登录或其他启动项。
    $run = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run'
    if ($Enabled) {
        $entry = Join-Path $script:SourceDir '更改SID.bat'
        $command = '"{0}" /d /c ""{1}" -Resume"' -f $env:ComSpec, $entry
        New-ItemProperty -LiteralPath $run -Name 'WinBoxSidDateResume' -PropertyType String -Value $command -Force | Out-Null
    } elseif ((Get-Item -LiteralPath $run).GetValueNames() -contains 'WinBoxSidDateResume') {
        Remove-ItemProperty -LiteralPath $run -Name 'WinBoxSidDateResume'
    }
}

function Start-SidLegacyDate {
    # 在改日期前持久化恢复所需的时间差，并保留开机恢复入口。
    $script:Stage = 'prepare-legacy-date'
    $now = Get-Date
    if ($now.Year -le 2019) { throw 'System date must be corrected before starting the legacy-date operation.' }
    $legacy = (New-Object DateTime(2019,4,3)).Add($now.TimeOfDay)
    $script:State.ClockShiftTicks = ($now.ToUniversalTime() - $legacy.ToUniversalTime()).Ticks
    $script:State.ClockRestorePending = $true
    Save-SidState
    Set-SidDateResume $true
    Write-SidLog ('Temporarily setting date to 2019-04-03; original UTC=' + $now.ToUniversalTime().ToString('o'))
    Set-Date -Date $legacy -ErrorAction Stop | Out-Null
}

function Restore-SidLegacyDate {
    if (-not $script:State.ClockRestorePending) { return }
    $script:Stage = 'restore-system-date'
    $now = Get-Date
    if ($now.Year -eq 2019) {
        $shift = [long]$script:State.ClockShiftTicks
        if ($shift -le 0) { throw 'Invalid saved clock offset; preserve state and correct system time manually.' }
        $target = $now.ToUniversalTime().AddTicks($shift).ToLocalTime()
        Write-SidLog ('Restoring system date to ' + $target.ToString('o'))
        Set-Date -Date $target -ErrorAction Stop | Out-Null
    } else {
        Write-SidLog 'System date is no longer in 2019; preserving current date instead of applying the offset twice.'
    }
    Set-SidDateResume $false
    $script:State.ClockRestorePending = $false
    try { Save-SidState } catch {
        $script:State.ClockRestorePending = $true
        Set-SidDateResume $true
        throw
    }
    Write-SidLog 'System date restoration completed.'
}

function Complete-SidCheck {
    param($Snapshot)
    if ($script:State.BeforeSid -notmatch '^S-1-5-21-\d+-\d+-\d+$' -or -not $script:State.Boot) {
        throw 'Invalid saved state; no changes performed. Preserve this state file for diagnosis.'
    }
    Write-SidLog ('BeforeSID={0}; AfterSID={1}; PreviousLog={2}' -f $script:State.BeforeSid, $Snapshot.Sid, $script:State.Log)
    if ($script:State.Boot -eq $Snapshot.Boot) {
        throw '上次任务尚未经过重启核验。请等待工具完成，勿重复执行或强制重启；工具若已异常退出，请先提供日志。'
    }
    Restore-SidLegacyDate
    if ($script:State.BeforeSid -eq $Snapshot.Sid) {
        $script:State.Phase = 'failed'
        Save-SidState
        throw '重启后 SID 没有变化，修改未成功。请提供本次及上次日志，不要连续重试。'
    }
    $script:State.Phase = 'succeeded'
    Save-SidState
    Write-SidLog '核验成功：重启后机器 SID 已改变。'
}

function Invoke-SidTool {
    param([string]$Tool)
    # 逐行记录工具的正常输出和报错，不记录授权密钥。
    $previous = $ErrorActionPreference
    $global:LASTEXITCODE = $null
    try {
        $ErrorActionPreference = 'Continue'
        & $Tool '/KEY:34D6g-4gTZk-voWtk-LZ' /F /R 2>&1 | ForEach-Object { Write-SidLog ([string]$_) }
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
    Write-SidLog ('ToolExitCode={0}' -f $code)
    if ($null -eq $code -or $code -ne 0) { throw ('SIDCHG failed, exit code: {0}. See tool output above.' -f $code) }
}

function Test-SidAdministrator {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Invoke-SidChange {
    param([switch]$CheckOnly)
    $script:Stage = 'permissions'
    if (-not (Test-SidAdministrator)) {
        throw '未获得管理员权限，未执行修改。请右键以管理员身份运行。'
    }
    $script:Stage = 'system-snapshot'
    $snapshot = Get-SidSnapshot
    Write-SidLog ('Windows={0}; Architecture={1}; NativeArchitecture={2}; PowerShell={3}; MachineSID={4}' -f
        $snapshot.Version, $env:PROCESSOR_ARCHITECTURE, $env:PROCESSOR_ARCHITEW6432, $PSVersionTable.PSVersion, $snapshot.Sid)
    $script:Stage = 'state-directory'
    $folder = Join-Path $env:ProgramData 'WinBox\SidChange'
    [IO.Directory]::CreateDirectory($folder) | Out-Null
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetSecurityDescriptorSddlForm('D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)')
    Set-Acl -LiteralPath $folder -AclObject $acl
    $script:StatePath = Join-Path $folder 'pending.clixml'
    if (Test-Path -LiteralPath $script:StatePath) {
        $script:State = Import-Clixml -LiteralPath $script:StatePath
        if (@('running', 'waiting', 'prepared') -contains $script:State.Phase) {
            $script:Stage = 'verify-after-reboot'
            Complete-SidCheck $snapshot
            return
        }
        if ($script:State.ClockRestorePending) { Restore-SidLegacyDate }
        if (@('failed', 'succeeded') -notcontains $script:State.Phase) { throw 'Unknown saved phase; no changes performed.' }
    }
    if ($CheckOnly) { Write-SidLog '没有待核验任务，未执行新修改。'; return }
    foreach ($legacy in @('C:\dt.txt', 'C:\showSid.txt')) {
        if (Test-Path -LiteralPath $legacy) { Write-SidLog ('Legacy file ignored as execution state: ' + $legacy) }
    }
    if ((Get-Date).Year -eq 2019 -and (Test-Path -LiteralPath 'C:\dt.txt')) {
        throw '发现旧脚本日期记录，且当前仍为 2019 年。请先恢复真实日期再运行。'
    }
    $script:Stage = 'tool-preflight'
    $arch = $env:PROCESSOR_ARCHITECTURE
    if ($env:PROCESSOR_ARCHITEW6432) { $arch = $env:PROCESSOR_ARCHITEW6432 }
    switch ($arch) {
        'AMD64' { $toolName = 'sidchg64-2.0p.exe' }
        'x86' { $toolName = 'sidchg-2.0p.exe' }
        default { throw ('Unsupported architecture: ' + $arch) }
    }
    $tool = Join-Path $script:SourceDir $toolName
    if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) { throw ('Missing SID tool: ' + $tool) }
    $script:State = @{ Phase = 'prepared'; BeforeSid = $snapshot.Sid; Boot = $snapshot.Boot; Log = $script:LogPath }
    Save-SidState
    $script:State.Phase = 'running'
    Save-SidState
    $script:Stage = 'sid-tool'
    Write-SidLog ('BEGIN tool=' + $toolName)
    try {
        Start-SidLegacyDate
        $script:Stage = 'sid-tool'
        Invoke-SidTool $tool
    } catch {
        $failure = $_
        try { Restore-SidLegacyDate } catch {
            Write-SidLog ('Clock restoration also failed; startup recovery retained: ' + $_.Exception.ToString())
        }
        $script:State.Phase = 'failed'
        try { Save-SidState } catch {
            Write-SidLog ('State save also failed; previous pending state retained: ' + $_.Exception.ToString())
        }
        throw $failure
    }
    # 工具接受任务后的保存失败不得改成 failed，磁盘上保留 running 阻止重复启动。
    $script:State.Phase = 'waiting'
    $script:Stage = 'save-waiting-state'
    Save-SidState
    Write-SidLog '工具已返回，此时不表示修改成功。请等待完成自动重启，重启后再次打开本功能核验；勿强制重启。'
}

function Start-SidChange {
    $script:Stage = 'startup'
    $script:LogWriteFailed = $false
    $script:SourceDir = Split-Path -Parent $script:EntryPath
    $script:LogPath = Join-Path $env:TEMP ('WinBox-SID-' + [Guid]::NewGuid().ToString('N') + '.log')
    $mutex = $null
    $locked = $false
    $code = 0
    try {
        Write-SidLog ('Log=' + $script:LogPath)
        $script:Stage = 'concurrency-lock'
        $mutex = New-Object Threading.Mutex($false, 'Global\WinBoxSidChange')
        try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
        if (-not $locked) { throw 'Another SID task is running; no changes performed.' }
        if ($Resume -and -not (Test-SidAdministrator)) {
            $arguments = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -Resume' -f $script:EntryPath
            $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
            $mutex.ReleaseMutex()
            $locked = $false
            Start-Process -FilePath $shell -ArgumentList $arguments -Verb RunAs -ErrorAction Stop
            Write-SidLog 'Requested administrator approval for startup date recovery.'
        } else {
            Invoke-SidChange -CheckOnly:$Resume
        }
    } catch {
        $code = 1
        Write-SidLog ('FAILED: ' + $_.Exception.ToString())
        Write-Host '修改未完成，请将日志文件发给维护人员。' -ForegroundColor Red
    } finally {
        if ($locked) { $mutex.ReleaseMutex() }
        if ($mutex) { $mutex.Close() }
        if ($script:LogWriteFailed) {
            Write-Host '主日志写入失败，原始信息已显示；请同时查看启动入口提示的备用日志。' -ForegroundColor Yellow
        }
        Write-Host ('日志文件：' + $script:LogPath)
    }
    return $code
}

# 点加载只定义函数，供不改系统的模拟验证使用。
if ($MyInvocation.InvocationName -ne '.') {
    $script:EntryPath = $MyInvocation.MyCommand.Path
    exit (Start-SidChange)
}
