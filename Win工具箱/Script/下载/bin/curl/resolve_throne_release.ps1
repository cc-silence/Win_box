param(
    [Parameter(Mandatory = $true)][string]$CurlPath,
    [Parameter(Mandatory = $true)][ValidateSet("32", "64")][string]$ArchSuffix,
    [string]$ProxyUrl = ""
)

# 作用：通过 GitHub releases/latest 跳转解析当前 Throne 版本和对应 Windows ZIP 地址。
# 输入：随工具箱携带的 curl、目标架构后缀和可选 HTTP 代理。
# 输出：成功时输出“版本标签|下载地址”；失败时输出 ERROR 并返回非零。
# 副作用：只访问 GitHub；代理请求失败时自动直连重试，不下载 ZIP 文件。

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$latestUrl = "https://github.com/throneproj/Throne/releases/latest"
$downloadBase = "https://github.com/throneproj/Throne/releases/download"

function Get-LatestRedirectUrl {
    param([string]$RequestedProxy)

    $arguments = @("-k", "-sS", "-L", "-o", "NUL", "-w", "%{url_effective}")
    if ($RequestedProxy) {
        $arguments += @("--proxy", $RequestedProxy)
    }
    $arguments += $latestUrl
    $result = (& $CurlPath @arguments | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $result) {
        throw "curl 无法获取 releases/latest 跳转地址。"
    }
    return $result
}

try {
    if (-not (Test-Path -LiteralPath $CurlPath -PathType Leaf)) {
        throw "缺少内置 curl：$CurlPath"
    }

    try {
        $finalUrl = Get-LatestRedirectUrl -RequestedProxy $ProxyUrl
    }
    catch {
        # 代理配置经常指向临时本地端口；失败后直连可避免无代理时完全无法使用下载功能。
        if (-not $ProxyUrl) { throw }
        $finalUrl = Get-LatestRedirectUrl -RequestedProxy ""
    }

    $match = [regex]::Match($finalUrl, "/releases/tag/([^/]+?)/?$")
    if (-not $match.Success) {
        throw "releases/latest 未跳转到带版本标签的页面：$finalUrl"
    }
    $tag = $match.Groups[1].Value.Trim()
    if (-not $tag) { throw "解析到的 Throne 版本标签为空。" }

    $assetName = "Throne-$tag-windows$ArchSuffix.zip"
    $downloadUrl = "$downloadBase/$tag/$assetName"
    $headArguments = @("-k", "--head", "--fail", "--location", "--silent", "--show-error", "--output", "NUL")
    if ($ProxyUrl) { $headArguments += @("--proxy", $ProxyUrl) }
    $headArguments += $downloadUrl
    & $CurlPath @headArguments
    if ($LASTEXITCODE -ne 0) {
        # 若代理只在跳转时故障，资源确认同样需要改为直连再检查一次。
        if ($ProxyUrl) {
            $headArguments = @("-k", "--head", "--fail", "--location", "--silent", "--show-error", "--output", "NUL", $downloadUrl)
            & $CurlPath @headArguments
        }
        if ($LASTEXITCODE -ne 0) { throw "GitHub 未提供当前 Throne $ArchSuffix 位资源：$assetName" }
    }

    [Console]::Write("$tag|$downloadUrl")
    exit 0
}
catch {
    [Console]::WriteLine("ERROR: " + $_.Exception.Message)
    exit 1
}
