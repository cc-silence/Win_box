param(
    [Parameter(Mandatory = $true)]
    [string]$Message,

    [ValidateSet('Y', 'N')]
    [string]$DefaultChoice = 'Y',

    [ValidateRange(1, 3600)]
    [int]$Seconds = 10,

    [switch]$CountdownOnly
)

# 在控制台中先固定显示提示，再只刷新倒计时数字；按 Y 确认、按 N 取消。
# 返回值：0 为确认下载，1 为取消。此脚本不读写配置或下载文件。
$prompt = $Message
if (-not $CountdownOnly) {
    $prompt = "$prompt [Y/N]"
}

$countdownPrefix = '，倒计时：'
[Console]::Write($prompt + $countdownPrefix)
for ($remaining = $Seconds; $remaining -gt 0; $remaining--) {
    [Console]::Write('{0,-6}' -f $remaining)

    $deadline = [DateTime]::UtcNow.AddSeconds(1)
    while ([DateTime]::UtcNow -lt $deadline) {
        if (-not $CountdownOnly -and [Console]::KeyAvailable) {
            $key = [Console]::ReadKey($true).KeyChar.ToString().ToUpperInvariant()
            if ($key -eq 'Y') {
                [Console]::WriteLine('')
                exit 0
            }
            if ($key -eq 'N') {
                [Console]::WriteLine('')
                exit 1
            }
        }
        Start-Sleep -Milliseconds 50
    }
    if ($remaining -gt 1) {
        [Console]::Write("`b`b`b`b`b`b")
    }
}

[Console]::WriteLine(' 秒')
if ($CountdownOnly) {
    exit 0
}
if ($DefaultChoice -eq 'Y') {
    exit 0
}
exit 1
