param(
    [ValidateSet('Geph','Psiphon')][string]$Product = 'Geph',
    [string]$HtmlPath,
    [switch]$SelfTest
)
$ErrorActionPreference = 'Stop'

function Get-OfficialDownload {
    param([string]$Html, [string]$Name)
    $links = @()
    foreach ($anchor in [regex]::Matches($Html, '(?is)<a\b[^>]*\bhref\s*=\s*["''](?<url>[^"'']+)["'']')) {
        $base = if ($Name -eq 'Geph') { [Uri]'https://geph.io/zhs' } else { [Uri]'https://psiphon.ca/zh/download.html' }
        $uri = $null
        $href = [Net.WebUtility]::HtmlDecode($anchor.Groups['url'].Value)
        if (-not [Uri]::TryCreate($base, $href, [ref]$uri)) { continue }
        if ($uri.Scheme -ne 'https' -or $uri.Port -ne 443 -or $uri.UserInfo -or $uri.Query -or $uri.Fragment) { continue }
        if ($Name -eq 'Geph') {
            if ($uri.Host -ne 'dl.geph.io') { continue }
            $match = [regex]::Match($uri.AbsolutePath, '^/geph-releases/windows-stable/(?<version>\d+(?:\.\d+){1,3})/geph-windows-setup\.exe$')
            if ($match.Success) {
                $links += [PSCustomObject]@{ Version=$match.Groups['version'].Value; Url=$uri.AbsoluteUri }
            }
        } elseif ($uri.Host -eq 'psiphon.ca' -and $uri.AbsolutePath -ceq '/psiphon3.exe') {
            return @{ final_num='psiphon3.exe'; download_url=$uri.AbsoluteUri }
        }
    }
    if ($Name -eq 'Geph' -and $links.Count) {
        $latest = $links | Sort-Object { [Version]$_.Version } -Descending | Select-Object -First 1
        return @{ final_num=$latest.Version; download_url=$latest.Url }
    }
    throw "No official $Name Windows download link found."
}

try {
    if ($SelfTest) {
        $html = ('x' * 90000) + '<a href="https://dl.geph.io/geph-releases/windows-stable/5.9.1/geph-windows-setup.exe" class="changed">Windows</a>'
        $r = Get-OfficialDownload $html 'Geph'
        if ($r.final_num -ne '5.9.1') { throw 'Geph long-line test failed.' }
        $r = Get-OfficialDownload ('x' * 90000 + '<a class="new" href="/psiphon3.exe">Windows</a>') 'Psiphon'
        if ($r.download_url -ne 'https://psiphon.ca/psiphon3.exe') { throw 'Psiphon long-line test failed.' }
        foreach ($name in @('Geph','Psiphon')) {
            foreach ($bad in @('', '<a href="https://evil.example/psiphon3.exe">bad</a>', '<a href="https://psiphon.ca/psiphon3.exe?x=1">bad</a>')) {
                $rejected = $false
                try { $null = Get-OfficialDownload $bad $name } catch { $rejected = $true }
                if (-not $rejected) { throw "Invalid $name page accepted." }
            }
        }
        Write-Output 'Official download parser self-test OK'
        exit 0
    }
    if (-not $HtmlPath -or -not (Test-Path -LiteralPath $HtmlPath -PathType Leaf)) { throw 'Page file is missing.' }
    if ((Get-Item -LiteralPath $HtmlPath).Length -gt 2MB) { throw 'Page exceeds 2 MiB.' }
    $result = Get-OfficialDownload ([IO.File]::ReadAllText($HtmlPath, [Text.Encoding]::UTF8)) $Product
    foreach ($key in @('final_num','download_url')) { Write-Output ($key + '=' + $result[$key]) }
    exit 0
} catch {
    [Console]::Error.WriteLine('Download link resolution failed: ' + $_.Exception.Message)
    exit 1
}
