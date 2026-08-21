param(
    [Parameter(Mandatory = $true)][string]$SearchHtmlPath,
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$Arch
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $SearchHtmlPath -PathType Leaf)) {
    exit 2
}

$targets = @{
    "Windows 10 1607" = @{ Product = "Windows 10"; Release = "1607"; Architectures = @("x64", "x86") }
    "Windows 10 1809" = @{ Product = "Windows 10"; Release = "1809"; Architectures = @("x64", "x86") }
    "Windows 10 21H2" = @{ Product = "Windows 10"; Release = "21H2"; Architectures = @("x64", "x86") }
    "Windows 11 22H2" = @{ Product = "Windows 11"; Release = "22H2"; Architectures = @("x64") }
    "Windows 11 23H2" = @{ Product = "Windows 11"; Release = "23H2"; Architectures = @("x64") }
    "Windows 11 24H2" = @{ Product = "Windows 11"; Release = "24H2"; Architectures = @("x64") }
    "Windows 11 25H2" = @{ Product = "Windows 11"; Release = "25H2"; Architectures = @("x64") }
}

if (-not $targets.ContainsKey($Version) -or $targets[$Version].Architectures -notcontains $Arch) {
    exit 4
}

$target = $targets[$Version]
$product = [regex]::Escape($target.Product)
$release = [regex]::Escape($target.Release)
$releasePattern = "\b$product(?:,)?\s+version\s+$release\b"
$cumulativePattern = "\bCumulative Update for\s+$product(?:,)?\s+version\s+$release\b"
$architecturePattern = "\bfor\s+$([regex]::Escape($Arch))(?:-based)?(?:\s+systems?)?\b"

$entries = @()
$html = [System.IO.File]::ReadAllText($SearchHtmlPath)
foreach ($row in [regex]::Split($html, "<tr[^>]*>", [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)) {
    $guidMatch = [regex]::Match($row, "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "IgnoreCase")
    if (-not $guidMatch.Success) { continue }
    $title = [regex]::Replace($row, "<[^>]+>", " ")
    # Catalog 偶尔会返回只有结构标记、没有标题文本的行；不能让该行中断
    # 整个更新列表的解析，直接跳过并继续检查其他完整结果。
    if ([string]::IsNullOrWhiteSpace($title)) { continue }
    $title = [regex]::Replace($title, "\s+", " ").Trim()
    $lower = $title.ToLowerInvariant()
    if ($lower.Contains(".net") -or $lower.Contains("preview") -or $lower.Contains("dynamic cumulative update")) { continue }
    if ($title -notmatch $releasePattern -or $title -notmatch $cumulativePattern -or $title -notmatch $architecturePattern) { continue }
    $kbMatch = [regex]::Match($title, "\bKB\d{6,8}\b", "IgnoreCase")
    if (-not $kbMatch.Success) { continue }

    $published = [datetime]::MinValue
    foreach ($dateMatch in [regex]::Matches($title, "\b\d{1,2}/\d{1,2}/\d{4}\b")) {
        try {
            $candidate = [datetime]::ParseExact($dateMatch.Value, "M/d/yyyy", [Globalization.CultureInfo]::InvariantCulture)
            if ($candidate -gt $published) { $published = $candidate }
        } catch { }
    }
    $entries += [pscustomobject]@{
        Guid = $guidMatch.Value.ToLowerInvariant()
        Kb = $kbMatch.Value.ToUpperInvariant()
        Published = $published
    }
}

$selected = $entries | Sort-Object @{ Expression = "Published"; Descending = $true }, @{ Expression = { [int]$_.Kb.Substring(2) }; Descending = $true } | Select-Object -First 1
if ($null -eq $selected) {
    exit 3
}
[Console]::Write($selected.Guid + "|" + $selected.Kb)
exit 0
