param(
    [Parameter(Mandatory = $true)][string]$CurlPath,
    [string]$ProxyUrl = ""
)

# 作用：从 VirtualBox 官方 7.0 旧版本页面解析最新 7.0 Windows 安装包和扩展包直链。
# 输入：随工具箱携带的 curl 及可选 HTTP 代理地址。
# 输出：成功时输出“版本|安装包地址|扩展包地址”；失败时输出 ERROR 并返回非零。
# 副作用：只读取官网页面并通过 HEAD 确认资源存在；代理模式下不会回退直连。

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$releasePageUrl = "https://www.virtualbox.org/wiki/Download_Old_Builds_7_0"

function Invoke-CurlText {
    param([string]$Url, [string]$RequestedProxy)

    $arguments = @("-k", "-sS", "--fail", "--location")
    if ($RequestedProxy) { $arguments += @("--proxy", $RequestedProxy) }
    else { $arguments += @("--noproxy", "*") }
    $arguments += $Url
    $content = (& $CurlPath @arguments | Out-String)
    if ($LASTEXITCODE -ne 0 -or -not $content) { throw "curl 无法读取 $Url" }
    return $content
}

function Test-RemoteFile {
    param([string]$Url, [string]$RequestedProxy)

    $arguments = @("-k", "--head", "--fail", "--location", "--silent", "--show-error", "--output", "NUL")
    if ($RequestedProxy) { $arguments += @("--proxy", $RequestedProxy) }
    else { $arguments += @("--noproxy", "*") }
    $arguments += $Url
    & $CurlPath @arguments
    return $LASTEXITCODE -eq 0
}

try {
    if (-not (Test-Path -LiteralPath $CurlPath -PathType Leaf)) { throw "缺少内置 curl：$CurlPath" }

    $page = Invoke-CurlText -Url $releasePageUrl -RequestedProxy $ProxyUrl

    # 页面同时列出多个 7.0 构建，按补丁版本和构建号倒序选择，而不是取 HTML 中偶然的第一项。
    $pattern = 'https?://download\.virtualbox\.org/virtualbox/(?<version>7\.0\.(?<patch>\d+))/VirtualBox-\k<version>-(?<build>\d+)-Win\.exe'
    $candidates = @()
    foreach ($match in [regex]::Matches($page, $pattern, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)) {
        $candidates += [pscustomobject]@{
            Version = $match.Groups["version"].Value
            Patch = [int]$match.Groups["patch"].Value
            Build = [int]$match.Groups["build"].Value
            InstallerUrl = $match.Value
        }
    }
    $selected = $candidates | Sort-Object Patch, Build -Descending | Select-Object -First 1
    if ($null -eq $selected) { throw "VirtualBox 官方页面未找到 Windows 7.0 安装包链接。" }

    # Extension Pack 文件名曾出现额外版本后缀，直接从同一官网页面取链接，不能自行拼接名称。
    $extensionPattern = 'https?://download\.virtualbox\.org/virtualbox/' + [regex]::Escape($selected.Version) + '/Oracle_VM_VirtualBox_Extension_Pack-[^"''<\s]+\.vbox-extpack'
    $extensionMatch = [regex]::Match($page, $extensionPattern, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    if (-not $extensionMatch.Success) { throw "VirtualBox 官方页面未找到 $($selected.Version) 的 Extension Pack 链接。" }
    $extpackUrl = $extensionMatch.Value
    $installerAvailable = Test-RemoteFile -Url $selected.InstallerUrl -RequestedProxy $ProxyUrl
    $extpackAvailable = Test-RemoteFile -Url $extpackUrl -RequestedProxy $ProxyUrl
    if (-not $installerAvailable -or -not $extpackAvailable) { throw "VirtualBox $($selected.Version) 安装包或扩展包未通过官方资源存在性检查。" }

    [Console]::Write("$($selected.Version)|$($selected.InstallerUrl)|$extpackUrl")
    exit 0
}
catch {
    [Console]::WriteLine("ERROR: " + $_.Exception.Message)
    exit 1
}
