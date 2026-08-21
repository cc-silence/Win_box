# WinBox 通用 GPO 防火墙脚本
# 把指定 EXE 写入本地组策略防火墙规则的出站允许条目，然后刷新策略让规则生效。
# 与系统组策略（HKLM\SOFTWARE\Policies\Microsoft\WindowsFirewall\FirewallRules）一致，
# 规则可在组策略编辑器里看到和管理，比本地 wf.msc 规则优先级更高（本机 AllowLocalPolicyMerge=0）。
# 参数：
#   -RuleGroup    规则名前缀，如 "WinBox Throne Updater"、"WinBox Hysteria"、"WinBox Mihomo"
#   -ProgramPath  一个或多个 EXE 完整路径（可多次传参）
#   -ResultPath   结果文件路径，成功写 CRLF 结尾的 "OK"，失败写 "ERROR: 原因"，供 BAT findstr /x 判定
#   -Elevate      当前非管理员时通过 UAC 提权后重新执行本脚本
#   -FullPathRuleNames 使用 EXE 完整路径作为规则显示名称；切换命名方式时会清理同路径旧规则
#   -SelfTest     只跑取值/解析逻辑自检，不修改任何规则
# 副作用：写入注册表 GPO 规则、执行 gpupdate；需要管理员权限（会触发 UAC）。
[CmdletBinding()]
param(
    [string]$ResultPath,
    [string]$RuleGroup = 'WinBox Persistent Outbound Allow',
    [ValidateNotNullOrEmpty()]
    [string[]]$ProgramPath,
    [string]$ProgramPathText,
    [switch]$Elevate,
    [switch]$DirectDownload,
    [switch]$HashRuleNames,
    [switch]$FullPathRuleNames,
    [switch]$Remove,
    [switch]$Check,
    [switch]$SelfTest
)

$ErrorActionPreference = 'Stop'
$gpoKey = 'HKLM:\SOFTWARE\Policies\Microsoft\WindowsFirewall\FirewallRules'
$localGpoSubKey = 'Software\Policies\Microsoft\WindowsFirewall\FirewallRules'

# IGroupPolicyObject 是 gpedit.msc 使用的本地组策略接口。直接修改 Policies 注册表键只会
# 改策略应用结果，gpedit 看不到且下次 gpupdate 可能覆盖；Save() 会真正更新 Registry.pol。
$localGpoSource = @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

[ComImport, Guid("EA502723-A23D-11D1-A7D3-0000F87571E3"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IGroupPolicyObject
{
    void New([MarshalAs(UnmanagedType.LPWStr)] string domainName, [MarshalAs(UnmanagedType.LPWStr)] string displayName, uint flags);
    void OpenDSGPO([MarshalAs(UnmanagedType.LPWStr)] string path, uint flags);
    void OpenLocalMachineGPO(uint flags);
    void OpenRemoteMachineGPO([MarshalAs(UnmanagedType.LPWStr)] string computerName, uint flags);
    void Save([MarshalAs(UnmanagedType.Bool)] bool machine, [MarshalAs(UnmanagedType.Bool)] bool add, ref Guid extensionGuid, ref Guid appGuid);
    void Delete();
    void GetName(IntPtr name, int maxLength);
    void GetDisplayName(IntPtr name, int maxLength);
    void SetDisplayName([MarshalAs(UnmanagedType.LPWStr)] string name);
    void GetPath(IntPtr path, int maxPath);
    void GetDSPath(uint section, IntPtr path, int maxPath);
    void GetFileSysPath(uint section, IntPtr path, int maxPath);
    void GetRegistryKey(uint section, out UIntPtr key);
    void GetOptions(out uint options);
    void SetOptions(uint options, uint mask);
    void GetType(out UIntPtr gpoType);
    void GetMachineName(IntPtr name, int maxLength);
    void GetPropertySheetPages(out UIntPtr pages);
}

public sealed class LocalGpoValue
{
    public string Name { get; set; }
    public string Value { get; set; }
}

public static class LocalGpoFirewallStore
{
    private const uint GPO_OPEN_LOAD_REGISTRY = 1;
    private const uint GPO_SECTION_MACHINE = 2;

    private static IGroupPolicyObject Open(out RegistryKey machineKey)
    {
        Type type = Type.GetTypeFromCLSID(new Guid("EA502722-A23D-11D1-A7D3-0000F87571E3"), true);
        IGroupPolicyObject gpo = (IGroupPolicyObject)Activator.CreateInstance(type);
        gpo.OpenLocalMachineGPO(GPO_OPEN_LOAD_REGISTRY);
        UIntPtr handle;
        gpo.GetRegistryKey(GPO_SECTION_MACHINE, out handle);
        IntPtr pointer = new IntPtr(unchecked((long)handle.ToUInt64()));
        machineKey = RegistryKey.FromHandle(new SafeRegistryHandle(pointer, false));
        return gpo;
    }

    public static LocalGpoValue[] Read(string subKey)
    {
        RegistryKey machineKey;
        IGroupPolicyObject gpo = Open(out machineKey);
        try
        {
            using (machineKey)
            using (RegistryKey key = machineKey.OpenSubKey(subKey, false))
            {
                if (key == null) return new LocalGpoValue[0];
                List<LocalGpoValue> values = new List<LocalGpoValue>();
                foreach (string name in key.GetValueNames())
                {
                    object value = key.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
                    if (value is string) values.Add(new LocalGpoValue { Name = name, Value = (string)value });
                }
                return values.ToArray();
            }
        }
        finally
        {
            Marshal.FinalReleaseComObject(gpo);
        }
    }

    public static void Apply(string subKey, string[] deleteNames, string[] names, string[] values)
    {
        if (names.Length != values.Length) throw new ArgumentException("names and values length mismatch");
        RegistryKey machineKey;
        IGroupPolicyObject gpo = Open(out machineKey);
        try
        {
            using (machineKey)
            using (RegistryKey key = machineKey.CreateSubKey(subKey, RegistryKeyPermissionCheck.ReadWriteSubTree))
            {
                foreach (string name in deleteNames) key.DeleteValue(name, false);
                for (int i = 0; i < names.Length; i++) key.SetValue(names[i], values[i], RegistryValueKind.String);
            }
            Guid registryExtension = new Guid("35378EAC-683F-11D2-A89A-00C04FBBCFA2");
            Guid registrySnapin = new Guid("0F6B957D-509E-11D1-A7CC-0000F87571E3");
            gpo.Save(true, true, ref registryExtension, ref registrySnapin);
        }
        finally
        {
            Marshal.FinalReleaseComObject(gpo);
        }
    }
}
'@

function Initialize-LocalGpoApi {
    if (-not ('LocalGpoFirewallStore' -as [type])) {
        Add-Type -TypeDefinition $localGpoSource -Language CSharp
    }
}

function ConvertTo-Base64Text {
    param([Parameter(Mandatory = $true)][string]$Text)
    return [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Text))
}

function New-ElevationCommand {
    param(
        [Parameter(Mandatory = $true)][string]$HelperPath,
        [Parameter(Mandatory = $true)][string]$ChildResultPath,
        [Parameter(Mandatory = $true)][string]$ChildRuleGroup,
        [string[]]$ChildProgramPath,
        [bool]$ChildDirectDownload,
        [bool]$ChildHashRuleNames,
        [bool]$ChildFullPathRuleNames,
        [bool]$ChildRemove
    )
    $values = @($HelperPath, $ChildResultPath, $ChildRuleGroup) | ForEach-Object { ConvertTo-Base64Text $_ }
    $programsValue = ConvertTo-Base64Text ($ChildProgramPath -join '|')
    $wrapper = @"
`$ErrorActionPreference = 'Stop'
try {
`$decode = { param([string]`$value) [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(`$value)) }
`$helper = & `$decode '$($values[0])'
`$result = & `$decode '$($values[1])'
`$group = & `$decode '$($values[2])'
`$programText = & `$decode '$programsValue'
if (-not (Test-Path -LiteralPath `$helper -PathType Leaf)) { throw `"missing helper: `$helper`" }
`$arguments = @{ ResultPath = `$result; RuleGroup = `$group; ProgramPathText = `$programText }
if ('$ChildDirectDownload' -eq 'True') { `$arguments.DirectDownload = `$true }
if ('$ChildHashRuleNames' -eq 'True') { `$arguments.HashRuleNames = `$true }
if ('$ChildFullPathRuleNames' -eq 'True') { `$arguments.FullPathRuleNames = `$true }
if ('$ChildRemove' -eq 'True') { `$arguments.Remove = `$true }
& `$helper @arguments
if (`$LASTEXITCODE -ne 0) { exit `$LASTEXITCODE }
exit 0
} catch {
throw
}
"@
    return [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($wrapper))
}

function Write-Result {
    # 结果文件以 CRLF 结尾，便于 BAT 用 findstr /x /c:"OK" 精确匹配。
    param([Parameter(Mandatory = $true)][string]$Text)
    try {
        $directory = [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($ResultPath))
        if (-not [string]::IsNullOrWhiteSpace($directory) -and -not [IO.Directory]::Exists($directory)) {
            [IO.Directory]::CreateDirectory($directory) | Out-Null
        }
        $textToWrite = $Text + "`r`n"
        $encoding = if ($Text -eq 'OK') { [Text.Encoding]::ASCII } else { [Text.UTF8Encoding]::new($false) }
        [IO.File]::WriteAllText($ResultPath, $textToWrite, $encoding)
        $actual = [IO.File]::ReadAllText($ResultPath, $encoding)
        if (-not [string]::Equals($actual, $textToWrite, [StringComparison]::Ordinal)) {
            throw 'result file verification failed'
        }
        return $Text
    } catch {
        throw "result file write failed: $($_.Exception.Message)"
    }
}

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-RuleFields {
    # 解析 "v2.30|Action=Allow|...|Name=x|...|App=y|..." 为字段哈希表。
    param([Parameter(Mandatory = $true)][string]$Value)
    $fields = @{}
    foreach ($part in ($Value -split '\|')) {
        $equalsIndex = $part.IndexOf('=')
        if ($equalsIndex -gt 0) {
            $key = $part.Substring(0, $equalsIndex)
            $val = $part.Substring($equalsIndex + 1)
            $fields[$key] = $val
        }
    }
    return $fields
}

function Test-RuleForProgram {
    # 判断某条 GPO 规则是否精确匹配规则名 + 程序路径。
    param(
        [Parameter(Mandatory = $true)][string]$Value,
        [Parameter(Mandatory = $true)][string]$RuleName,
        [Parameter(Mandatory = $true)][string]$Program
    )
    $fields = Get-RuleFields $Value
    return ($fields.Name -eq $RuleName -and $fields.App -ieq $Program)
}

if ($SelfTest) {
    if (-not (Test-RuleForProgram -Value 'v2.30|Action=Allow|Active=TRUE|Dir=Out|App=C:\a.exe|Name=WinBox Test - a.exe|Desc=x|' -RuleName 'WinBox Test - a.exe' -Program 'C:\a.exe')) { exit 1 }
    if (Test-RuleForProgram -Value 'v2.30|Action=Allow|Active=TRUE|Dir=Out|App=C:\a.exe|Name=other|' -RuleName 'WinBox Test - a.exe' -Program 'C:\a.exe') { exit 1 }
    if (Test-RuleForProgram -Value 'v2.30|Action=Allow|Active=TRUE|Dir=Out|App=C:\b.exe|Name=WinBox Test - a.exe|' -RuleName 'WinBox Test - a.exe' -Program 'C:\a.exe') { exit 1 }
    exit 0
}

if (-not $Check -and [string]::IsNullOrWhiteSpace($ResultPath)) {
    Write-Error 'ResultPath is required unless SelfTest is used.'
    exit 1
}

if (-not [string]::IsNullOrWhiteSpace($ProgramPathText)) {
    $ProgramPath = [string[]]@($ProgramPathText -split '\|' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
}

if ($Elevate -and -not (Test-IsAdministrator)) {
    try {
        $powershellPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        if (-not (Test-Path -LiteralPath $powershellPath -PathType Leaf)) { throw "missing Windows PowerShell: $powershellPath" }
        $encoded = New-ElevationCommand -HelperPath $PSCommandPath -ChildResultPath $ResultPath -ChildRuleGroup $RuleGroup -ChildProgramPath $ProgramPath -ChildDirectDownload ([bool]$DirectDownload) -ChildHashRuleNames ([bool]$HashRuleNames) -ChildFullPathRuleNames ([bool]$FullPathRuleNames) -ChildRemove ([bool]$Remove)
        $process = Start-Process -FilePath $powershellPath -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -EncodedCommand $encoded" -Wait -PassThru
        if ($null -eq $process -or $null -eq $process.ExitCode) { throw 'elevated helper returned no exit code' }
        if ($process.ExitCode -ne 0) { exit 1 }
        exit 0
    } catch {
        try { Write-Result ('ERROR: elevation failed: ' + $_.Exception.Message) | Out-Null } catch { }
        exit 1
    }
}

$operationText = if ($Remove) { '删除' } else { '配置' }

try {
    if (-not [string]::IsNullOrWhiteSpace($ProgramPathText)) {
        $ProgramPath = [string[]]@($ProgramPathText -split '\|' | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    }
    $desired = New-Object 'System.Collections.Generic.List[object]'
    if ($DirectDownload) {
        $normalizedPrograms = @($ProgramPath)
        if ($normalizedPrograms.Count -ne 1) {
            throw "DirectDownload requires exactly one curl program path; count=$($normalizedPrograms.Count); values=$($normalizedPrograms -join ';')"
        }
        $curl = [string]$normalizedPrograms[0]
        if (-not (Test-Path -LiteralPath $curl -PathType Leaf)) { throw "program does not exist: $curl" }
        # LocalGPO 的 v2.30 字符串在部分系统不接受逗号端口列表；写入后规则会留在
        # Registry.pol，却不会进入 ActiveStore。GPO 锁定模式因此只按随包 curl 路径放行。
        $desired.Add([pscustomobject]@{ Name = 'WinToolbox Direct - Bundled curl'; App = $curl; Value = "v2.30|Action=Allow|Active=TRUE|Dir=Out|App=$curl|Name=WinToolbox Direct - Bundled curl|Desc=WinToolbox direct-download bundled curl rule|" })
        $dnsApp = Join-Path $env:SystemRoot 'System32\svchost.exe'
        $desired.Add([pscustomobject]@{ Name = 'WinToolbox Direct - DNS'; App = $dnsApp; Value = "v2.30|Action=Allow|Active=TRUE|Dir=Out|App=$dnsApp|Svc=Dnscache|Protocol=17|RPort=53|Name=WinToolbox Direct - DNS|Desc=WinToolbox direct-download DNS Client rule|" })
    } else {
        if (-not $ProgramPath -or $ProgramPath.Count -eq 0) { throw 'no program paths provided' }
        foreach ($rawProgram in $ProgramPath) {
            $program = [string]$rawProgram
            if ([string]::IsNullOrWhiteSpace($program)) { continue }
            if (-not (Test-Path -LiteralPath $program -PathType Leaf)) { throw "program does not exist: $program" }
            $ruleName = if ($HashRuleNames) {
                $sha1 = [Security.Cryptography.SHA1]::Create()
                try {
                    $hashBytes = $sha1.ComputeHash([Text.Encoding]::UTF8.GetBytes($program.ToLowerInvariant()))
                    $digest = ([BitConverter]::ToString($hashBytes) -replace '-', '').Substring(0, 10).ToLowerInvariant()
                } finally { $sha1.Dispose() }
                "$RuleGroup - $digest - $([IO.Path]::GetFileName($program))"
            } elseif ($FullPathRuleNames) {
                # 路径命名模式用于需要从规则列表直接看出目标位置的程序。
                $program
            } else {
                "$RuleGroup - $([IO.Path]::GetFileName($program))"
            }
            $desired.Add([pscustomobject]@{ Name = $ruleName; App = $program; Value = "v2.30|Action=Allow|Active=TRUE|Dir=Out|App=$program|Name=$ruleName|Desc=WinBox GPO persistent outbound allow|" })
        }
    }

    if ($Check) {
        $policyPath = Join-Path $env:SystemRoot 'System32\GroupPolicy\Machine\Registry.pol'
        if (-not (Test-Path -LiteralPath $policyPath -PathType Leaf)) { exit 1 }
        $policyText = [Text.Encoding]::Unicode.GetString([IO.File]::ReadAllBytes($policyPath))
        foreach ($item in $desired) {
            if ($policyText.IndexOf("Name=$($item.Name)|", [StringComparison]::OrdinalIgnoreCase) -lt 0) { exit 1 }
            if ($policyText.IndexOf("App=$($item.App)|", [StringComparison]::OrdinalIgnoreCase) -lt 0) { exit 1 }
        }
        exit 0
    }

    if (-not (Test-IsAdministrator)) { throw 'administrator privileges are required' }

    # 提权后的 PowerShell 窗口必须明确说明用途和进度，避免用户误以为窗口卡死而手动关闭。
    try { $Host.UI.RawUI.WindowTitle = "Win工具箱 - 防火墙规则$operationText" } catch { }
    Write-Host ''
    Write-Host "Win工具箱正在$operationText防火墙规则，请勿关闭此窗口。" -ForegroundColor Cyan
    Write-Host ''
    Write-Host '[1/3] 正在读取现有规则...'

    Initialize-LocalGpoApi
    $sourceRules = @([LocalGpoFirewallStore]::Read($localGpoSubKey))
    $deleteNames = New-Object 'System.Collections.Generic.List[string]'
    $ownedPrograms = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    foreach ($item in $desired) { [void]$ownedPrograms.Add([string]$item.App) }
    foreach ($sourceRule in $sourceRules) {
        $fields = Get-RuleFields ([string]$sourceRule.Value)
        $owned = if ($DirectDownload) {
            $fields.Name -eq 'WinToolbox Direct - Bundled curl' -or $fields.Name -eq 'WinToolbox Direct - DNS'
        } elseif ($FullPathRuleNames) {
            # 同时按旧规则组和程序路径识别，确保命名切换后不遗留重复规则。
            ($fields.Name -and $fields.Name.StartsWith("$RuleGroup - ", [StringComparison]::OrdinalIgnoreCase)) -or
                ($fields.App -and $ownedPrograms.Contains([string]$fields.App))
        } else {
            $fields.Name -and $fields.Name.StartsWith("$RuleGroup - ", [StringComparison]::OrdinalIgnoreCase)
        }
        if ($owned) { $deleteNames.Add([string]$sourceRule.Name) }
    }
    $addNames = New-Object 'System.Collections.Generic.List[string]'
    $addValues = New-Object 'System.Collections.Generic.List[string]'
    if (-not $Remove) {
        foreach ($item in $desired) {
            $addNames.Add(([guid]::NewGuid().ToString('B').ToUpperInvariant()))
            $addValues.Add([string]$item.Value)
        }
    }

    Write-Host '[2/3] 正在写入本地组策略...'
    [LocalGpoFirewallStore]::Apply($localGpoSubKey, $deleteNames.ToArray(), $addNames.ToArray(), $addValues.ToArray())

    # gpupdate 将 Registry.pol 的规则应用到运行时策略存储。
    Write-Host '[3/3] 正在刷新系统策略，请稍候...'
    & gpupdate.exe /target:computer /force | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "gpupdate failed with exit code $LASTEXITCODE" }

    Write-Result 'OK' | Out-Null
    Write-Host ''
    Write-Host "防火墙规则$operationText完成。" -ForegroundColor Green
    if (-not $Remove) { Write-Output ("created LocalGPO rules for: " + (($desired | ForEach-Object App) -join '; ')) }
    exit 0
} catch {
    $message = $_.Exception.Message -replace '[\r\n]+', ' '
    Write-Host ''
    Write-Host "防火墙规则$operationText失败，请返回原窗口查看详细日志。" -ForegroundColor Red
    try { Write-Result ("ERROR: " + $message) | Out-Null } catch { }
    exit 1
}

