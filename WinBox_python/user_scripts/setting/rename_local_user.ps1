param([string]$AccountSid = '')

$ErrorActionPreference = 'Stop'
$script:Delegated = $false
$Host.UI.RawUI.WindowTitle = '更改用户名'

function Test-LocalUserName {
    param([string]$Name, [string[]]$ExistingNames = @())
    if ([string]::IsNullOrWhiteSpace($Name) -or $Name.Length -gt 20) { return $false }
    if ($Name -ne $Name.Trim() -or $Name.EndsWith('.') -or $Name -match '^\.+$') { return $false }
    if ($Name -match '["/\\\[\]:;|=,+*?<>@\p{C}]') { return $false }
    return $ExistingNames -notcontains $Name
}

function Get-NameSuggestion {
    param([string[]]$ExistingNames)
    $listPath = Join-Path $PSScriptRoot 'bin\计算机名称.ini'
    $names = @()
    if (Test-Path -LiteralPath $listPath -PathType Leaf) {
        $names = @([IO.File]::ReadAllLines($listPath, [Text.Encoding]::GetEncoding(936)) |
            ForEach-Object { $_.Trim() } |
            Where-Object { -not $_.StartsWith(';') -and (Test-LocalUserName $_ $ExistingNames) } |
            Select-Object -Unique)
    }
    if ($names.Count -gt 0) { return Get-Random -InputObject $names }
    for ($attempt = 0; $attempt -lt 10; $attempt++) {
        $candidate = 'User' + (Get-Random -Minimum 10000 -Maximum 99999)
        if (Test-LocalUserName $candidate $ExistingNames) { return $candidate }
    }
    throw '没有可用的新用户名，请检查预置名称列表。'
}

function Invoke-UserRename {
    # 必须在提权前记住账户身份，输入另一个管理员的凭据时也不能改错账户。
    if (-not $AccountSid) {
        $AccountSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    }
    if ($AccountSid -notmatch '^S-1-5-21-(\d+-){3}\d+$') {
        throw '当前身份不是可重命名的普通 Windows 用户账户。'
    }
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    $isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    $needsNative = [Environment]::Is64BitOperatingSystem -and -not [Environment]::Is64BitProcess
    if (-not $isAdmin -or $needsNative) {
        $nativePowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        if ($needsNative) {
            $nativePowerShell = Join-Path $env:SystemRoot 'Sysnative\WindowsPowerShell\v1.0\powershell.exe'
        }
        $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
            ('"{0}"' -f $PSCommandPath), '-AccountSid', $AccountSid)
        try {
            $launch = @{ FilePath = $nativePowerShell; ArgumentList = $arguments }
            if (-not $isAdmin) { $launch.Verb = 'RunAs' }
            Start-Process @launch
            $script:Delegated = $true
        } catch {
            throw '未获得管理员授权，用户名没有修改。'
        }
        return
    }

    if (-not (Get-Command Rename-LocalUser -ErrorAction SilentlyContinue)) {
        throw '当前系统缺少本地账户管理组件，需要 Windows 10/11 的 64 位 Windows PowerShell。'
    }
    $sid = New-Object Security.Principal.SecurityIdentifier($AccountSid)
    $user = Get-LocalUser -SID $sid
    if ([string]$user.PrincipalSource -ne 'Local') {
        throw '此按钮只修改本地账户登录名。Microsoft 账户或域账户请通过相应账户管理页面修改。'
    }
    $oldName = $user.Name
    $existing = @(Get-LocalUser | Select-Object -ExpandProperty Name)
    $suggestion = Get-NameSuggestion $existing
    Write-Host ''
    Write-Host ('当前用户名：' + $oldName) -ForegroundColor Green
    Write-Host ('推荐新名称：' + $suggestion) -ForegroundColor Green
    Write-Host '修改的是本地账户登录名；密码、账户权限和用户文件夹路径保持不变。'
    Write-Host '完成后请保存工作，再自行注销并重新登录；本脚本不会自动注销或重启。'
    $newName = Read-Host '输入新用户名（直接回车使用推荐名称，输入 Q 退出）'
    if ($newName -eq 'Q') { return }
    if ([string]::IsNullOrWhiteSpace($newName)) { $newName = $suggestion }
    if (-not (Test-LocalUserName $newName $existing)) {
        throw '新用户名不可用：请使用 1 至 20 个字符，避开特殊符号、首尾空格、末尾句点和已存在的账户名。'
    }
    if ((Read-Host ('确认把 [' + $oldName + '] 改为 [' + $newName + ']？输入 Y 确认')) -ne 'Y') {
        Write-Host '已取消，用户名没有修改。'
        return
    }
    if ((Get-LocalUser -SID $sid).Name -ne $oldName) {
        throw '确认期间账户名称已发生变化，本次停止修改，请重新打开。'
    }

    $winlogonKey = 'HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
    $autoEnabled = [Microsoft.Win32.Registry]::GetValue($winlogonKey, 'AutoAdminLogon', '')
    $autoName = [Microsoft.Win32.Registry]::GetValue($winlogonKey, 'DefaultUserName', '')
    $syncAutoLogon = ($autoEnabled -eq '1' -and $autoName -eq $oldName)
    $renamed = $false
    try {
        Rename-LocalUser -SID $sid -NewName $newName
        $renamed = $true
        if ((Get-LocalUser -SID $sid).Name -cne $newName) { throw '重命名后的名称核实失败。' }
        if ($syncAutoLogon) {
            # 只同步已有自动登录的用户名，不读取或更改密码、自动登录开关。
            [Microsoft.Win32.Registry]::SetValue($winlogonKey, 'DefaultUserName', $newName)
        }
    } catch {
        $reason = $_.Exception.Message
        if ($renamed) {
            try {
                Rename-LocalUser -SID $sid -NewName $oldName
                if ($syncAutoLogon) { [Microsoft.Win32.Registry]::SetValue($winlogonKey, 'DefaultUserName', $autoName) }
            } catch {
                throw ('修改失败且未能完整恢复，请检查本地账户名称和自动登录设置。原因：' + $reason)
            }
            throw ('修改未完成，已恢复原用户名。原因：' + $reason)
        }
        throw ('Windows 拒绝修改用户名。原因：' + $reason)
    }
    Write-Host ''
    Write-Host ('用户名已从 ' + $oldName + ' 改为 ' + $newName + '。') -ForegroundColor Green
    Write-Host '账户身份和用户文件夹路径未变。请保存工作后注销并重新登录。'
}

try {
    Invoke-UserRename
} catch {
    Write-Host ('修改未完成：' + $_.Exception.Message) -ForegroundColor Red
}
if (-not $script:Delegated -and $Host.Name -eq 'ConsoleHost') {
    [void](Read-Host '按回车关闭')
}
