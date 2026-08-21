param([Parameter(Mandatory = $true)][string]$HtmlPath)

# 此脚本只读取 BAT 已通过 WinBox 内置 curl 下载的本地 HTML，不发起网络请求。
$ErrorActionPreference = "Stop"
if ([string]::IsNullOrWhiteSpace($HtmlPath) -or -not (Test-Path -LiteralPath $HtmlPath -PathType Leaf)) {
    exit 3
}

$html = [System.IO.File]::ReadAllText($HtmlPath)
if ([string]::IsNullOrWhiteSpace($html)) {
    exit 4
}
$match = [regex]::Match(
    $html,
    '(https?://[^"''\s]*idman[^"''\s]*\.exe)',
    [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
)
if (-not $match.Success) {
    exit 5
}

$url = $match.Groups[1].Value

$filename = ($url.Split("/")[-1]).Split("?")[0]
$versionMatch = [regex]::Match(
    $filename,
    'idman(\d)(\d+)build(\d+)',
    [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
)
$version = if ($versionMatch.Success) {
    "{0}.{1}.{2}" -f $versionMatch.Groups[1].Value, $versionMatch.Groups[2].Value, $versionMatch.Groups[3].Value
} else {
    "unknown"
}

[ordered]@{
    success = $true
    name = "IDM"
    version = $version
    url = $url
    filename = $filename
    architecture = "x86"
    source = "https://www.internetdownloadmanager.com/download.html"
    notes = "IDM official direct link; 30-day trial."
} | ConvertTo-Json -Compress -Depth 3
