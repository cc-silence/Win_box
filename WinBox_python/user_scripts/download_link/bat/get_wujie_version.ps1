param([Parameter(Mandatory = $true)][string]$ReadmePath)

# 此脚本只解析 BAT 通过 WinBox 内置 curl 下载的本地 README，不发起网络请求。
$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $ReadmePath -PathType Leaf)) {
    exit 2
}

$content = [System.IO.File]::ReadAllText($ReadmePath)
$match = [regex]::Match($content, 'Windows版[：:]\s*无界浏览\s*([\d.]+)')
if ($match.Success) {
    [Console]::Write($match.Groups[1].Value)
} else {
    [Console]::Write("latest")
}
