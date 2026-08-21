param(
    [Parameter(Mandatory = $true)][string]$DialogHtmlPath,
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$Arch,
    [Parameter(Mandatory = $true)][string]$Kb
)

# 此脚本只解析 curl POST 返回的本地 Catalog 响应，不发起网络请求。
$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $DialogHtmlPath -PathType Leaf)) {
    exit 2
}

$html = [System.IO.File]::ReadAllText($DialogHtmlPath)
$candidates = @()
foreach ($match in [regex]::Matches($html, "https?://[^'`"\s]+?\.(?:msu|cab)", [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)) {
    $url = $match.Value
    $filename = (($url -split '/')[-1] -split '\?')[0]
    if ($filename -notmatch [regex]::Escape($Kb) -or $filename -notmatch [regex]::Escape($Arch)) { continue }
    $candidates += $url
}
if (-not $candidates) {
    exit 3
}
$downloadUrl = $candidates | Sort-Object @{ Expression = { if ($_.ToLowerInvariant().EndsWith('.msu')) { 0 } else { 1 } } } | Select-Object -First 1

$filename = ($downloadUrl -split '/')[-1] -split '\?' | Select-Object -First 1
$shortName = $Version -replace 'Windows 10', 'Win10' -replace 'Windows 11', 'Win11'
[ordered]@{
    success = $true
    name = "$Version Monthly Update"
    version = $Kb
    url = $downloadUrl
    filename = $filename
    architecture = $Arch
    source = 'https://www.catalog.update.microsoft.com/'
    notes = "$shortName $Arch monthly cumulative update from Microsoft Update Catalog."
} | ConvertTo-Json -Compress -Depth 3
