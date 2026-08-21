param(
    [Parameter(Mandatory = $true)][string]$SupportHtmlPath,
    [Parameter(Mandatory = $true)][string]$Kb
)

# Parses only the Microsoft Support KB page downloaded by the BAT caller.
$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $SupportHtmlPath -PathType Leaf)) {
    exit 2
}

$html = [System.IO.File]::ReadAllText($SupportHtmlPath)
$titleMatch = [regex]::Match($html, "<h1[^>]*>(?<title>.*?)</h1>", "IgnoreCase, Singleline")
if (-not $titleMatch.Success) {
    exit 3
}

$title = [regex]::Replace($titleMatch.Groups["title"].Value, "<[^>]+>", " ")
$title = [regex]::Replace($title, "\s+", " ").Trim()
if ([string]::IsNullOrWhiteSpace($title)) {
    exit 3
}

# The Support title is authoritative: reject preview/OOB pages and mismatched KBs.
if ($title -notmatch [regex]::Escape($Kb)) {
    exit 4
}
if ($title -match "preview|out-of-band") {
    exit 5
}

[Console]::Write($title)
exit 0
