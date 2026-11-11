param([string]$HtmlPath, [switch]$SelfTest)
$ErrorActionPreference = 'Stop'

function Get-TorBundleLinks {
    param([string]$Html)
    # 只接受官方页面实际列出的正式版链接，不按浏览器版本拼造地址。
    $base = [Uri]'https://download.torproject.org/tor/'
    $links = @()
    $pattern = '^/torbrowser/(?<version>\d+(?:\.\d+)+)/tor-expert-bundle-windows-(?<arch>x86_64|i686)-\k<version>\.tar\.gz$'
    foreach ($anchor in [regex]::Matches($Html, '(?is)<a\b[^>]*\bhref\s*=\s*["''](?<url>[^"'']+)["'']')) {
        $uri = $null
        if (-not [Uri]::TryCreate($base, $anchor.Groups['url'].Value, [ref]$uri)) { continue }
        if ($uri.Scheme -ne 'https' -or $uri.Host -ne 'dist.torproject.org' -or $uri.Port -ne 443 -or $uri.UserInfo -or $uri.Query -or $uri.Fragment) { continue }
        $match = [regex]::Match($uri.AbsolutePath, $pattern)
        if ($match.Success) {
            $links += New-Object PSObject -Property @{ Version=$match.Groups['version'].Value; Arch=$match.Groups['arch'].Value; Url=$uri.AbsoluteUri }
        }
    }
    if (-not $links.Count) { throw 'No official Windows stable Expert Bundle download links found.' }
    $latest = ($links | Sort-Object { [Version]$_.Version } -Descending | Select-Object -First 1).Version
    $text = [regex]::Replace($Html, '<[^>]+>', ' ')
    $core = [regex]::Match($text, [regex]::Escape($latest) + '[\s\p{Cf}]*\(tor\s+(?<core>\d+(?:\.\d+)+)\)\s+Stable\b')
    $coreVersion = 'unknown'
    if ($core.Success) { $coreVersion = $core.Groups['core'].Value }
    $result = @{ final_num=$latest; num=$coreVersion; urlTor64=''; urlTor32='' }
    foreach ($link in $links) {
        if ($link.Version -ne $latest) { continue }
        if ($link.Arch -eq 'x86_64') { $result.urlTor64 = $link.Url }
        if ($link.Arch -eq 'i686') { $result.urlTor32 = $link.Url }
    }
    return $result
}

try {
    if ($SelfTest) {
        $html = '<th>9.9.9 (tor 0.4.9.1) <span>Stable</span></th><a href="https://dist.torproject.org/torbrowser/9.9.9/tor-expert-bundle-windows-x86_64-9.9.9.tar.gz">download</a>'
        $result = Get-TorBundleLinks $html
        if ($result.final_num -ne '9.9.9' -or $result.num -ne '0.4.9.1' -or -not $result.urlTor64 -or $result.urlTor32) { throw 'Tor bundle parser self-test failed.' }
        Write-Output 'Tor bundle parser self-test OK'
        exit 0
    }
    if (-not $HtmlPath -or -not (Test-Path -LiteralPath $HtmlPath -PathType Leaf)) { throw 'Tor page file is missing.' }
    if ((Get-Item -LiteralPath $HtmlPath).Length -gt 2MB) { throw 'Tor page is larger than the permitted 2 MiB.' }
    $result = Get-TorBundleLinks ([IO.File]::ReadAllText($HtmlPath, [Text.Encoding]::UTF8))
    foreach ($key in @('final_num','num','urlTor64','urlTor32')) { Write-Output ($key + '=' + $result[$key]) }
    exit 0
} catch {
    [Console]::Error.WriteLine('Tor link resolution failed: ' + $_.Exception.Message)
    exit 1
}
