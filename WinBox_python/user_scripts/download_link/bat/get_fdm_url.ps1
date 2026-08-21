<#
.SYNOPSIS
    从 FDM 下载页面提取 Windows 安装包 URL 和版本号。
.DESCRIPTION
    供 下载FDM.bat 调用，使用 curl 获取页面后用正则提取。
    输出格式：URL|版本号（一行，管道符分隔），BAT 脚本解析。
#>

$ErrorActionPreference = "SilentlyContinue"
$page = Join-Path $env:TEMP "fdm_page.html"

if (-not (Test-Path $page)) {
    exit 1
}

$html = Get-Content $page -Raw -Encoding UTF8
if (-not $html) {
    exit 1
}

# 提取下载链接：匹配 href 中含 fdm 和 setup.exe 的 URL
$url = ""
# 优先匹配 x64 版本
$m = [regex]::Match($html, 'href=["'']([^"'']*fdm[^"'']*x64[^"'']*setup[^"'']*\.exe)["'']')
if ($m.Success) {
    $url = $m.Groups[1].Value
} else {
    # 退化：匹配任意 fdm setup exe
    $m = [regex]::Match($html, 'href=["'']([^"'']*fdm[^"'']*setup[^"'']*\.exe)["'']')
    if ($m.Success) {
        $url = $m.Groups[1].Value
    }
}

# 补全相对路径
if ($url -and -not $url.StartsWith("http")) {
    $url = "https://www.freedownloadmanager.org" + $url
}

# 提取版本号：从页面文本匹配 "FDM x.xx.x"（最新版本的文件名无版本号，必须从页面提取）
$ver = "unknown"
$m = [regex]::Match($html, 'FDM\s+([\d]+\.[\d]+(?:\.[\d]+)?)')
if ($m.Success) {
    $ver = $m.Groups[1].Value
}

if ($url) {
    Write-Output "$url|$ver"
    exit 0
}

exit 1
