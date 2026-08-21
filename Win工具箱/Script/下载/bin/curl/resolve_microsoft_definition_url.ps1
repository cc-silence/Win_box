param(
    [Parameter(Mandatory = $true)][string]$CurlPath,
    [Parameter(Mandatory = $true)][ValidateSet("x86", "x64")][string]$Arch,
    [string]$ProxyUrl = ""
)

# 作用：解析 Microsoft Defender 离线病毒库的当前最终下载地址。
# 输入：CurlPath 为内置 curl，Arch 为 x86/x64，ProxyUrl 为空时强制直连。
# 输出：成功时仅输出 definitionupdates.microsoft.com 的最终 URL；失败时输出 ERROR 并返回非零。
# 副作用：只查询 Microsoft 跳转地址，不下载病毒库文件，不修改配置或文件。

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$goUrl = "https://go.microsoft.com/fwlink/?LinkID=121721&arch=$Arch"

function Resolve-WithCurl {
    param([string[]]$Arguments)

    $url = (& $CurlPath @Arguments | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $url) { return "" }
    return $url
}

try {
    if (-not (Test-Path -LiteralPath $CurlPath -PathType Leaf)) { throw "缺少内置 curl：$CurlPath" }

    $baseArguments = @("-k", "--head", "--fail", "--location", "--connect-timeout", "15", "--max-time", "45", "--silent", "--show-error", "--output", "NUL", "--write-out", "%{url_effective}")
    if ($ProxyUrl) {
        $finalUrl = Resolve-WithCurl -Arguments ($baseArguments + @("--proxy", $ProxyUrl, $goUrl))
        if (-not $finalUrl) { throw "无法通过代理访问 $goUrl" }
    }
    else {
        # 部分网络会让 go.microsoft.com 的首个 DNS 地址连接失败，逐个尝试 A 记录。
        $ips = @(Resolve-DnsName go.microsoft.com -Type A -ErrorAction Stop | Where-Object { $_.IPAddress } | Select-Object -ExpandProperty IPAddress -Unique)
        if ($ips.Count -eq 0) { throw "未找到 go.microsoft.com 的 IPv4 地址" }

        $finalUrl = ""
        foreach ($ip in $ips) {
            $finalUrl = Resolve-WithCurl -Arguments ($baseArguments + @("--noproxy", "*", "--resolve", "go.microsoft.com:443:$ip", $goUrl))
            if ($finalUrl) { break }
        }
        if (-not $finalUrl) { throw "所有 go.microsoft.com IPv4 地址均无法直连" }
    }

    $uri = [uri]$finalUrl
    if ($uri.Scheme -ne "https" -or $uri.Host -notmatch "(^|\.)definitionupdates\.microsoft\.com$") {
        throw "Microsoft 跳转返回了非预期地址：$finalUrl"
    }
    [Console]::Write($finalUrl)
    exit 0
}
catch {
    [Console]::WriteLine("ERROR: " + $_.Exception.Message)
    exit 1
}
