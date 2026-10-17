# 只读检查已生效的下载规则；名称、路径、方向和服务必须同时匹配。
param([string]$ProgramPath, [switch]$LocalRules, [switch]$SelfTest)
$ErrorActionPreference = 'Stop'

function Test-DirectRule {
    param($Rule, [string]$Program, [bool]$Dns, [bool]$LocalMode)
    if (-not $Rule.Enabled -or $Rule.Direction -ne 2 -or $Rule.Action -ne 1 -or ($Rule.Profiles -ne 7 -and $Rule.Profiles -ne 2147483647)) { return $false }
    if ($Dns) {
        return $Rule.ServiceName -eq 'Dnscache' -and $Rule.Protocol -eq 17 -and $Rule.RemotePorts -eq '53' -and
            ([string]::IsNullOrEmpty($Rule.ApplicationName) -or $Rule.ApplicationName -ieq "$env:SystemRoot\System32\svchost.exe")
    }
    if ($Rule.ApplicationName -ine $Program -or -not [string]::IsNullOrEmpty($Rule.ServiceName)) { return $false }
    if (-not $LocalMode) { return $Rule.Protocol -eq 256 }
    return $Rule.Protocol -eq 6 -and (($Rule.RemotePorts -split ',' | Sort-Object) -join ',') -eq '443,80'
}

if ($SelfTest) {
    $program = 'C:\fixture\curl.exe'
    $rule = [pscustomobject]@{Enabled=$true;Direction=2;Action=1;Profiles=7;ApplicationName=$program;ServiceName='';Protocol=6;RemotePorts='80,443'}
    if (-not (Test-DirectRule $rule $program $false $true)) { exit 1 }
    foreach ($field in @('Enabled','Direction','Action','Profiles','ApplicationName','ServiceName','Protocol','RemotePorts')) {
        $changed = $rule.PSObject.Copy()
        $changed.$field = @{Enabled=$false;Direction=1;Action=0;Profiles=1;ApplicationName='C:\old\curl.exe';ServiceName='other';Protocol=17;RemotePorts='80'}[$field]
        if (Test-DirectRule $changed $program $false $true) { exit 2 }
    }
    $rule.Protocol=256
    if (-not (Test-DirectRule $rule $program $false $false)) { exit 3 }
    $rule.ServiceName='Dnscache';$rule.Protocol=17;$rule.RemotePorts='53';$rule.ApplicationName=''
    if (-not (Test-DirectRule $rule $program $true $true)) { exit 4 }
    $rule.ServiceName='other'
    if (Test-DirectRule $rule $program $true $true) { exit 5 }
    Write-Output 'SELF_TEST_OK'
    exit 0
}

$policy = $null
try {
    if (-not (Test-Path -LiteralPath $ProgramPath -PathType Leaf)) { exit 1 }
    $program = [IO.Path]::GetFullPath($ProgramPath)
    $policy = New-Object -ComObject HNetCfg.FwPolicy2
    $curl = $false; $dns = $false
    foreach ($rule in $policy.Rules) {
        if ($rule.Name -eq 'WinToolbox Direct - Bundled curl' -and (Test-DirectRule $rule $program $false ([bool]$LocalRules))) { $curl = $true }
        if ($rule.Name -eq 'WinToolbox Direct - DNS' -and (Test-DirectRule $rule $program $true ([bool]$LocalRules))) { $dns = $true }
        if ($curl -and $dns) { exit 0 }
    }
    exit 1
} catch { exit 1 }
finally {
    if ($null -ne $policy) { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($policy) }
}
