param(
    [Parameter(Mandatory = $true)][ValidateSet("FDM", "IDM")][string]$Product,
    [Parameter(Mandatory = $true)][string]$CurlPath,
    [ValidateSet("x64", "x86")][string]$Arch = "x64",
    [string]$ProxyUrl = ""
)

# 作用：从 FDM 或 IDM 官方下载页面提取当前 Windows 安装包地址。
# 输入：产品名、内置 curl、FDM 所需架构和可选 HTTP 代理。
# 输出：成功时输出“版本|下载地址|proxy/direct”；失败时输出 ERROR 并返回非零。
# 副作用：仅访问官网下载页并确认资源存在，不会在代理模式下擅自回退直连。

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$pages = @{ FDM = "https://www.freedownloadmanager.org/download.htm"; IDM = "https://www.internetdownloadmanager.com/download.html" }

function Get-PageContent {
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
    $usedProxy = -not [string]::IsNullOrWhiteSpace($ProxyUrl)
    $page = Get-PageContent -Url $pages[$Product] -RequestedProxy $ProxyUrl

    if ($Product -eq "FDM") {
        $pattern = 'https?://[^"''<\s]*fdm_' + [regex]::Escape($Arch) + '_setup\.exe'
        $urls = [regex]::Matches($page, $pattern, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase) | ForEach-Object { $_.Value } | Select-Object -Unique
        if (-not $urls) { throw "FDM 官网未提供 $Arch Windows 安装包链接。" }
        $downloadUrl = $urls | Sort-Object @{ Expression = { if ($_ -match '/latest/') { 0 } else { 1 } } } | Select-Object -First 1
        $versionMatch = [regex]::Match($page, 'FDM\s+(\d+\.\d+(?:\.\d+)?)', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
        $version = if ($versionMatch.Success) { $versionMatch.Groups[1].Value } else { "latest" }
    }
    else {
        $match = [regex]::Match($page, 'https?://download\.internetdownloadmanager\.com/idman[^"''<\s]+\.exe', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
        if (-not $match.Success) { throw "IDM 官网未提供当前安装包链接。" }
        $downloadUrl = $match.Value
        $filename = ($downloadUrl -split '/')[-1]
        $versionMatch = [regex]::Match($filename, 'idman(\d)(\d+)build(\d+)', [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
        $version = if ($versionMatch.Success) { "$($versionMatch.Groups[1].Value).$($versionMatch.Groups[2].Value).$($versionMatch.Groups[3].Value)" } else { "latest" }
    }

    if (-not (Test-RemoteFile -Url $downloadUrl -RequestedProxy $ProxyUrl)) { throw "$Product 官方安装包未通过资源存在性检查。" }
    $channel = if ($usedProxy) { "proxy" } else { "direct" }
    [Console]::Write("$version|$downloadUrl|$channel")
    exit 0
}
catch {
    [Console]::WriteLine("ERROR: " + $_.Exception.Message)
    exit 1
}
