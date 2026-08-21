# Extract 7-Zip download URL from official page HTML
# Input: 7z_page.html in TEMP directory
# Output: download URL (full or relative)

$html = Get-Content -Path "$env:TEMP\7z_page.html" -Raw -Encoding UTF8

# Match href containing 7z download link
$pattern = 'href="([^"]*7z\d+(?:-x64|-arm64)?\.exe)"'
$allMatches = [regex]::Matches($html, $pattern)

if ($allMatches.Count -eq 0) {
    Write-Output ""
    exit 1
}

# Prefer x64
$arch = $env:ARCH
if (-not $arch) { $arch = "x64" }

$url = ""
foreach ($m in $allMatches) {
    $href = $m.Groups[1].Value
    if ($arch -eq "x64" -and $href -match "x64\.exe$") {
        $url = $href
        break
    } elseif ($arch -ne "x64" -and $href -notmatch "x64" -and $href -match "\.exe$") {
        $url = $href
        break
    }
}

# Fallback to first match
if (-not $url) {
    $url = $allMatches[0].Groups[1].Value
}

Write-Output $url
