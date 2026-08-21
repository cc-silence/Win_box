param(
    [Parameter(Mandatory = $true)][string]$Product,
    [Parameter(Mandatory = $true)][string]$Release,
    [Parameter(Mandatory = $true)][string]$Arch,
    [Parameter(Mandatory = $true)][string]$CurlPath,
    [string]$ProxyUrl = ""
)

# 作用：查询指定 Windows 版本最新的常规月度累积更新并返回官方直链。
# 输入：产品名、发布版本、架构、内置 curl 及可选 HTTP 代理。输出：下载地址|KB 编号|发布日期年月。
# 副作用：仅请求 Microsoft Update Catalog，不下载补丁、不修改配置或本地文件。

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$catalogSearchUrl = "https://www.catalog.update.microsoft.com/Search.aspx"
$catalogDialogUrl = "https://www.catalog.update.microsoft.com/DownloadDialog.aspx"
$userAgent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"

function Get-CatalogPage {
    param([string]$Uri, [string]$Method = "GET", [string]$Body = "")

    # 统一使用内置 curl 联网，防火墙只需放行工具箱自身文件，不放行全部 PowerShell 脚本。
    $arguments = @("-k", "-sS", "--fail", "--location", "--connect-timeout", "45", "--max-time", "45", "--user-agent", $userAgent)
    if ($ProxyUrl) { $arguments += @("--proxy", $ProxyUrl) }
    else { $arguments += @("--noproxy", "*") }
    # updateIDs 的 JSON 已在调用处编码为表单字段。必须用 --data-raw 原样发送：
    # Windows PowerShell 调用原生 curl 时会破坏参数内的双引号，导致 Catalog 收到无效 JSON。
    if ($Method -eq "POST") { $arguments += @("--request", "POST", "--header", "Content-Type: application/x-www-form-urlencoded", "--data-raw", $Body) }
    $content = (& $CurlPath @arguments $Uri | Out-String)
    if ($LASTEXITCODE -ne 0 -or -not $content) { throw "curl 无法读取 $Uri" }
    return $content
}

function Get-LatestMonthlyEntry {
    param([string]$CatalogHtml)

    # 只接受第二个星期二发布的常规累积更新，避免误选预览、带外、动态更新或 .NET 包。
    $releasePattern = "\b" + [regex]::Escape($Product) + "(?:,)?\s+version\s+" + [regex]::Escape($Release) + "\b"
    $archPattern = "\bfor\s+" + [regex]::Escape($Arch) + "(?:-based)?(?:\s+systems?)?\b"
    $cumulativePattern = "\bCumulative Update for\s+" + [regex]::Escape($Product) + "(?:,)?\s+version\s+" + [regex]::Escape($Release) + "\b"
    $entries = @()
    foreach ($row in [regex]::Split($CatalogHtml, '<tr[^>]*>', 'IgnoreCase')) {
        $guid = [regex]::Match($row, '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', 'IgnoreCase')
        if (-not $guid.Success) { continue }
        $title = [System.Net.WebUtility]::HtmlDecode([regex]::Replace($row, '<[^>]+>', ' '))
        $title = [regex]::Replace($title, '\s+', ' ').Trim()
        if ($title -notmatch $releasePattern -or $title -notmatch $archPattern -or $title -notmatch $cumulativePattern) { continue }
        if ($title -match '\.NET|preview|out-of-band|dynamic cumulative update') { continue }
        $kb = [regex]::Match($title, '\bKB\d{6,8}\b', 'IgnoreCase')
        $date = [regex]::Match($title, '\b(\d{1,2}/\d{1,2}/\d{4})\b')
        if (-not $kb.Success -or -not $date.Success) { continue }
        try { $published = [datetime]::ParseExact($date.Groups[1].Value, "M/d/yyyy", [Globalization.CultureInfo]::InvariantCulture) } catch { continue }
        if ($published.DayOfWeek -ne [DayOfWeek]::Tuesday -or $published.Day -lt 8 -or $published.Day -gt 14) { continue }
        $entries += [pscustomobject]@{ Guid = $guid.Value.ToLowerInvariant(); Kb = $kb.Value.ToUpperInvariant(); Published = $published }
    }
    $entry = $entries | Sort-Object Published -Descending | Select-Object -First 1
    if ($null -eq $entry) { throw "Microsoft Update Catalog 未找到 $Product $Release $Arch 的常规月度累积更新。" }
    return $entry
}

function Get-DownloadUrl {
    param([pscustomobject]$Entry)

    # 必须由 Catalog 搜索结果中的 GUID 获取下载对话框，不能根据 KB 编号猜测 CDN 地址。
    # 先编码 JSON 值再拼接字段名，避免 curl/PowerShell 的原生命令参数转换丢失 JSON 双引号。
    $updateIds = '[{{"size":0,"uidInfo":"{0}","updateID":"{0}"}}]' -f $Entry.Guid
    $body = "updateIDs=" + [uri]::EscapeDataString($updateIds)
    $dialog = Get-CatalogPage -Uri $catalogDialogUrl -Method "POST" -Body $body
    $urls = @()
    foreach ($match in [regex]::Matches($dialog, 'https?://[^''"\s]+?\.(?:msu|cab)(?:\?[^''"\s]*)?', 'IgnoreCase')) {
        $url = [System.Net.WebUtility]::HtmlDecode($match.Value)
        $filename = (($url -split '/')[-1] -split '\?')[0]
        if ($filename -match [regex]::Escape($Entry.Kb) -and $filename -match [regex]::Escape($Arch)) { $urls += $url }
    }
    if (-not $urls) { throw "Catalog 下载对话框未返回与 $($Entry.Kb) 对应的 $Arch MSU/CAB 文件。" }
    return $urls | Sort-Object @{ Expression = { if ($_.Split('?')[0].ToLowerInvariant().EndsWith('.msu')) { 0 } else { 1 } } } | Select-Object -First 1
}

try {
    if (-not (Test-Path -LiteralPath $CurlPath -PathType Leaf)) { throw "缺少内置 curl：$CurlPath" }
    $query = "$Product $Release $Arch Cumulative Update"
    $entry = Get-LatestMonthlyEntry -CatalogHtml (Get-CatalogPage -Uri ($catalogSearchUrl + "?q=" + [uri]::EscapeDataString($query)))
    $url = Get-DownloadUrl -Entry $entry
    [Console]::Write($url + "|" + $entry.Kb + "|" + $entry.Published.ToString("yyyyMM"))
    exit 0
}
catch {
    [Console]::WriteLine("ERROR: " + $_.Exception.Message)
    exit 1
}
