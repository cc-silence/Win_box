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
$installer = [regex]::Match(
    $html,
    '(https?://[^"\s]*VirtualBox-(\d+\.\d+\.\d+)-\d+-Win\.exe)'
)
if (-not $installer.Success) {
    exit 5
}

$extension = [regex]::Match(
    $html,
    '(https?://[^"\s]*Oracle_VirtualBox_Extension_Pack-[^"\s]*\.vbox-extpack)'
)
$extensionUrl = if ($extension.Success) { $extension.Groups[1].Value } else { "" }
$installerUrl = $installer.Groups[1].Value
$installerFilename = ($installerUrl.Split("/")[-1]).Split("?")[0]
$downloads = @(
    [ordered]@{
        url = $installerUrl
        filename = $installerFilename
        name = "VirtualBox installer"
    }
)
if ($extensionUrl) {
    $downloads += [ordered]@{
        url = $extensionUrl
        filename = ($extensionUrl.Split("/")[-1]).Split("?")[0]
        name = "VirtualBox Extension Pack"
    }
}

[ordered]@{
    success = $true
    name = "VirtualBox"
    version = $installer.Groups[2].Value
    url = $installerUrl
    filename = $installerFilename
    downloads = $downloads
    architecture = "x64"
    source = "https://www.virtualbox.org/wiki/Downloads"
    notes = if ($extensionUrl) { "VirtualBox official direct links with Extension Pack." } else { "VirtualBox official direct link; Extension Pack was not found." }
} | ConvertTo-Json -Compress -Depth 4
