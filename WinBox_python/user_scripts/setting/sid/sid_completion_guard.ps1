param(
    [ValidateSet('Capture','Complete')][string]$Action,
    [switch]$SelfTest
)
$ErrorActionPreference = 'Stop'
$statePath = Join-Path $env:ProgramData 'WinBox\SID\single.json'

function Get-MachineSid {
    $prefixes = @(Get-CimInstance Win32_UserAccount -Filter 'LocalAccount=True' -OperationTimeoutSec 15 |
        ForEach-Object {
            if ($_.SID -match '^(S-1-5-21-\d+-\d+-\d+)-\d+$') { $Matches[1] }
        } | Sort-Object -Unique)
    if ($prefixes.Count -ne 1) { throw 'Cannot identify a unique local machine SID.' }
    return $prefixes[0]
}

function Assert-RegularPath {
    param([string]$Path)
    $item = Get-Item -LiteralPath $Path -Force
    while ($null -ne $item) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked paths cannot be cleaned.' }
        $item = $item.Parent
    }
}

function Get-CurrentSnapshot {
    $boot = Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Microsoft-Windows-Kernel-General'; Id=12} -MaxEvents 1
    return @{
        MachineSid = Get-MachineSid
        BootId = [string]$boot.RecordId
        Profile = [IO.Path]::GetFullPath($env:USERPROFILE)
        Rid = ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value -split '-')[-1]
    }
}

function Test-Completion {
    param($Saved, $Now)
    if ($Saved.MachineSid -notmatch '^S-1-5-21-\d+-\d+-\d+$' -or $Now.MachineSid -notmatch '^S-1-5-21-\d+-\d+-\d+$') { throw 'Invalid machine SID record.' }
    if ($Saved.MachineSid -eq $Now.MachineSid) { throw 'Machine SID has not changed. Protect was preserved.' }
    if (-not $Saved.BootId -or -not $Now.BootId -or $Saved.BootId -eq $Now.BootId) { throw 'No completed reboot detected. Protect was preserved.' }
    if ($Saved.Profile -ine $Now.Profile -or $Saved.Rid -ne $Now.Rid) { throw 'The original user profile is not active. Protect was preserved.' }
}

function Remove-OldProtectDirectories {
    param($Saved, [string]$Root)
    if (-not (Test-Path -LiteralPath $Root)) { return }
    Assert-RegularPath $Root
    $targets = @()
    foreach ($name in @($Saved.Directories)) {
        if ($name -notmatch ('^' + [regex]::Escape($Saved.MachineSid) + '-\d+$')) { throw 'Invalid Protect directory record.' }
        $target = Join-Path $Root $name
        if (-not (Test-Path -LiteralPath $target)) { continue }
        Assert-RegularPath $target
        $pending = New-Object 'Collections.Generic.Stack[string]'
        $pending.Push($target)
        while ($pending.Count) {
            foreach ($item in Get-ChildItem -LiteralPath ($pending.Pop()) -Force) {
                if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked Protect content cannot be cleaned.' }
                if ($item.PSIsContainer) { $pending.Push($item.FullName) }
            }
        }
        $targets += $target
    }
    foreach ($target in $targets) { Remove-Item -LiteralPath $target -Recurse -Force }
}

try {
    if ($SelfTest) {
        $saved = @{MachineSid='S-1-5-21-1-2-3'; BootId='10'; Profile='C:\Users\Test'; Rid='1000'}
        $now = @{MachineSid='S-1-5-21-4-5-6'; BootId='20'; Profile='C:\Users\Test'; Rid='1000'}
        Test-Completion $saved $now
        foreach ($field in @('MachineSid','BootId','Profile','Rid')) {
            $bad = $now.Clone()
            $bad[$field] = if ($field -eq 'Profile') { 'C:\Users\Other' } elseif ($field -eq 'Rid') { '1001' } else { $saved[$field] }
            $rejected = $false
            try { Test-Completion $saved $bad } catch { $rejected = $true }
            if (-not $rejected) { throw "Completion guard failed: $field" }
        }
        Write-Output 'SID completion guard self-test OK'
        exit 0
    }
    $now = Get-CurrentSnapshot
    $protectRoot = Join-Path $now.Profile 'AppData\Roaming\Microsoft\Protect'
    if ($Action -eq 'Capture') {
        $now.Directories = @()
        if (Test-Path -LiteralPath $protectRoot) {
            Assert-RegularPath $protectRoot
            $now.Directories = @(Get-ChildItem -LiteralPath $protectRoot -Directory -Force |
                Where-Object { $_.Name -match ('^' + [regex]::Escape($now.MachineSid) + '-\d+$') } |
                ForEach-Object { $_.Name })
        }
        $parent = Split-Path -Parent $statePath
        $null = New-Item -Path $parent -ItemType Directory -Force
        Assert-RegularPath $parent
        if (Test-Path -LiteralPath $statePath) { Assert-RegularPath $statePath }
        [IO.File]::WriteAllText($statePath, ($now | ConvertTo-Json -Depth 4), [Text.Encoding]::UTF8)
        Write-Output ('Machine SID before change: ' + $now.MachineSid)
    } elseif ($Action -eq 'Complete') {
        if (-not (Test-Path -LiteralPath $statePath -PathType Leaf)) { throw 'SID operation record is missing. Protect was preserved.' }
        Assert-RegularPath $statePath
        $saved = [IO.File]::ReadAllText($statePath, [Text.Encoding]::UTF8) | ConvertFrom-Json
        Test-Completion $saved $now
        Remove-OldProtectDirectories $saved $protectRoot
        Remove-Item -LiteralPath $statePath -Force
        Write-Output ('Machine SID after change: ' + $now.MachineSid)
    } else { throw 'An action is required.' }
    exit 0
} catch {
    [Console]::Error.WriteLine('SID verification failed: ' + $_.Exception.Message)
    exit 1
}
