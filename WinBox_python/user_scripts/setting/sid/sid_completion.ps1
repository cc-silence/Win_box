[CmdletBinding()]
param([Parameter(Mandatory=$true)][ValidateSet('Capture','Complete','Failed')][string]$Mode)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$script:StateRoot = Join-Path $env:ProgramData 'WinBox-SID-Completion'

# 限制状态目录为管理员与系统可写，拒绝目录链接和不可信的既有目录。
function Initialize-CompletionRoot {
    if (Test-Path -LiteralPath $script:StateRoot) {
        $item = Get-Item -LiteralPath $script:StateRoot -Force
        if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Invalid completion state directory.'
        }
        $owner = (Get-Acl -LiteralPath $script:StateRoot).GetOwner([Security.Principal.SecurityIdentifier]).Value
        if ($owner -notin @('S-1-5-18','S-1-5-32-544')) { throw 'Untrusted completion state directory owner.' }
    } else { New-Item -ItemType Directory -Path $script:StateRoot | Out-Null }
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true,$false)
    $admin = New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')
    $acl.SetOwner($admin)
    foreach ($sid in @('S-1-5-18','S-1-5-32-544')) {
        $identity = New-Object Security.Principal.SecurityIdentifier($sid)
        $rule = New-Object Security.AccessControl.FileSystemAccessRule($identity,'FullControl','ContainerInherit,ObjectInherit','None','Allow')
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $script:StateRoot -AclObject $acl
}

# 本地账户编号去掉最后一段得到机器编号，多个账户必须给出一致结果。
function Get-MachineSid {
    $prefixes = @(Get-CimInstance -ClassName Win32_UserAccount -Filter 'LocalAccount=True' -OperationTimeoutSec 15 |
        Where-Object { $_.SID -match '^S-1-5-21-\d+-\d+-\d+-\d+$' } |
        ForEach-Object { $_.SID -replace '-\d+$','' } | Sort-Object -Unique)
    if ($prefixes.Count -ne 1) { throw 'Cannot determine one consistent local machine SID.' }
    return [string]$prefixes[0]
}

# 使用系统启动事件标记，避免修改日期被误认为已经重启。
function Get-BootMarker {
    $event = Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-Kernel-General';Id=12} -MaxEvents 1 -ErrorAction Stop
    return ('{0}|{1}' -f $event.RecordId,$event.TimeCreated.ToUniversalTime().ToString('o'))
}

function Get-CurrentUserSid { return [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }
function Get-ProtectRoot { return [IO.Path]::GetFullPath((Join-Path $env:APPDATA 'Microsoft\Protect')) }

# 检查目标的全部父目录，拒绝目录联接导致清理越界。
function Assert-PlainAncestors([string]$Path) {
    $current = New-Object IO.DirectoryInfo([IO.Path]::GetFullPath($Path))
    while ($null -ne $current) {
        if ((Test-Path -LiteralPath $current.FullName) -and
            ((Get-Item -LiteralPath $current.FullName -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw ('Linked Protect ancestor is not allowed: ' + $current.FullName)
        }
        $current = $current.Parent
    }
}

# 工具仍在后台运行时绝不核验或清理。
function Assert-CompletionIdle {
    if (@(Get-Process -ErrorAction Stop | Where-Object { $_.ProcessName -like 'sidchg*' }).Count -gt 0) {
        throw 'SIDCHG is still running. Protect has not been cleaned.'
    }
}

# 只使用已锁定目录内的固定文件，拒绝状态文件链接。
function Get-CompletionStatePath {
    $path = Join-Path $script:StateRoot 'pending.json'
    if ((Test-Path -LiteralPath $path) -and ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Completion state must not be a link.'
    }
    return $path
}
function Save-CompletionState($State) {
    $path = Get-CompletionStatePath
    $json = $State | ConvertTo-Json -Depth 4
    [IO.File]::WriteAllText($path,$json,(New-Object Text.UTF8Encoding($false)))
}

# 修改前只记录旧目录名和身份信息，不读取或删除密钥内容。
function Capture-CompletionState {
    Assert-CompletionIdle
    $machine = Get-MachineSid
    $user = Get-CurrentUserSid
    if ($user -notmatch ('^'+[regex]::Escape($machine)+'-\d+$')) {
        throw 'A matching local user account is required for Protect cleanup.'
    }
    $root = Get-ProtectRoot
    Assert-PlainAncestors $root
    $names = @()
    if (Test-Path -LiteralPath $root) {
        if ((Get-Item -LiteralPath $root -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Protect root must not be a link.'
        }
        $names = @(Get-ChildItem -LiteralPath $root -Directory -Force | ForEach-Object { $_.Name })
    }
    $state = [pscustomobject]@{Version=1;Phase='Started';MachineSid=$machine;UserRid=($user -split '-')[-1];
        BootMarker=(Get-BootMarker);ProtectRoot=$root;OldDirectories=@($names)}
    Save-CompletionState $state
    Write-Output ('[sid-before] MachineSID='+$machine+'; old Protect directories='+$names.Count)
}

# 失败状态不能进入删除分支，防止部分修改被当作成功。
function Mark-CompletionFailed {
    $path = Get-CompletionStatePath
    if (-not (Test-Path -LiteralPath $path)) { return }
    $state = [IO.File]::ReadAllText($path) | ConvertFrom-Json
    $state.Phase = 'Failed'
    Save-CompletionState $state
    Write-Output '[completion] Tool did not succeed; Protect cleanup disabled.'
}

# 删除前检查整棵目标目录，拒绝符号链接或目录联接越出用户目录。
function Assert-PlainTree([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw ('Refusing linked cleanup target: '+$Path) }
    if ($item.PSIsContainer) {
        foreach ($child in @(Get-ChildItem -LiteralPath $Path -Force)) { Assert-PlainTree $child.FullName }
    }
}

# 必须同时满足已重启、机器编号改变、同一用户目录及无已知失败，才清理旧目录。
function Complete-ConfirmedChange {
    Assert-CompletionIdle
    $path = Get-CompletionStatePath
    if (-not (Test-Path -LiteralPath $path)) { throw 'No trusted before-change snapshot. Protect has not been cleaned.' }
    $state = [IO.File]::ReadAllText($path) | ConvertFrom-Json
    if ($state.Version -ne 1) { throw 'Unsupported completion state version.' }
    if ($state.Phase -eq 'Completed') { Write-Output '[completion] Already checked; no repeated cleanup.'; return }
    if ($state.Phase -ne 'Started') { throw 'Previous tool run failed. Protect has not been cleaned.' }
    if ($state.MachineSid -notmatch '^S-1-5-21-\d+-\d+-\d+$' -or $state.UserRid -notmatch '^\d+$') {
        throw 'Invalid before-change SID.'
    }
    if ((Get-BootMarker) -eq $state.BootMarker) { throw 'No reboot since snapshot. Protect has not been cleaned.' }
    $current = Get-MachineSid
    Write-Output ('[sid-check] Before='+$state.MachineSid+'; After='+$current)
    if ($current -eq $state.MachineSid) { throw 'Machine SID is unchanged. Protect has not been cleaned.' }
    if ((Get-CurrentUserSid) -ne ($current+'-'+$state.UserRid)) { throw 'Different logged-on account. Protect has not been cleaned.' }
    $root = Get-ProtectRoot
    Assert-PlainAncestors $root
    if (-not [string]::Equals($root,$state.ProtectRoot,[StringComparison]::OrdinalIgnoreCase)) {
        throw 'User profile path changed. Protect has not been cleaned.'
    }
    $targets = @()
    foreach ($name in @($state.OldDirectories)) {
        if ([string]::IsNullOrWhiteSpace($name) -or $name -eq '.' -or $name -eq '..' -or
            $name.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0 -or [IO.Path]::GetFileName($name) -ne $name) {
            throw 'Invalid old Protect directory name.'
        }
        $target = Join-Path $root $name
        if (Test-Path -LiteralPath $target) {
            $item = Get-Item -LiteralPath $target -Force
            if (-not $item.PSIsContainer) { throw 'Cleanup target is no longer a directory.' }
            Assert-PlainTree $target
            $targets += $target
        }
    }
    if ($targets.Count -gt 0) { Assert-PlainTree $root }
    foreach ($target in $targets) {
        Remove-Item -LiteralPath $target -Recurse -Force -ErrorAction Stop
        if (Test-Path -LiteralPath $target) { throw ('Cleanup target still exists: '+$target) }
        Write-Output ('[protect-cleanup] Removed old directory: '+$target)
    }
    $state.Phase = 'Completed'
    Save-CompletionState $state
    Write-Output '[completion] Machine SID changed after reboot; old Protect directories cleaned.'
}

try {
    Initialize-CompletionRoot
    switch ($Mode) {
        'Capture' { Capture-CompletionState }
        'Complete' { Complete-ConfirmedChange }
        'Failed' { Mark-CompletionFailed }
    }
    exit 0
} catch {
    Write-Output ('[completion] ERROR: '+$_.Exception.Message)
    exit 1
}
