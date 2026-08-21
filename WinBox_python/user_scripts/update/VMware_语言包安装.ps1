<#
VMware 中文语言包辅助安装脚本。

参数依次为：VMware 安装包、VMware 安装目录、实际登录用户名、WinBox 本次更新工作目录、
由 VMware_更新.bat 从安装包文件名解析出的 VMware 版本。

语言包来源为随包发布的固定补丁包 VMware_17_zh_CN_补丁包.7z（无密码，解压后为 zh_CN\
目录下的三个语言文件）。使用 WinBox 随包 7-Zip 解压。

VMware 17 及更早版本自带中文，直接跳过语言包处理；主版本高于 17 时才强制使用随包补丁。
补丁包或 7-Zip 缺失时写入说明并返回 0；解压、完整性校验、复制或写偏好失败时返回非 0，
避免异常被静默忽略。
#>

param(
    [string]$InstallerPath,
    [string]$VmwareDirectory,
    [string]$UserName,
    [string]$Workspace,
    [string]$VmwareVersion
)

$ErrorActionPreference = 'Stop'
$notePath = Join-Path $Workspace 'winbox-update-note.txt'

function Save-Note {
    param([string]$Message)
    New-Item -ItemType Directory -Path $Workspace -Force | Out-Null
    $Message | Set-Content -LiteralPath $notePath -Encoding UTF8
}

function Skip-Package {
    param([string]$Reason)
    Save-Note "已跳过中文语言包：$Reason"
    exit 0
}

if (-not (Test-Path -LiteralPath $InstallerPath -PathType Leaf)) {
    Save-Note "中文语言包安装失败：找不到 VMware 安装包：$InstallerPath"
    exit 1
}
if (-not (Test-Path -LiteralPath $VmwareDirectory -PathType Container)) {
    Save-Note "中文语言包安装失败：找不到 VMware 安装目录：$VmwareDirectory"
    exit 1
}

# VMware 17 及旧版本安装包自带中文资源，不能再用 17 补丁重复覆盖。VMware 25H2
# 这类版本字符串可能不是纯数字，统一取开头的主版本号判断。
$majorVersionMatch = [regex]::Match([string]$VmwareVersion, '^\s*(\d+)')
if (-not $majorVersionMatch.Success) {
    Skip-Package "无法从安装包解析的版本“$VmwareVersion”识别主版本，未应用中文语言包补丁。"
}
$majorVersion = [int]$majorVersionMatch.Groups[1].Value
if ($majorVersion -le 17) {
    Skip-Package "VMware ${VmwareVersion} 自带中文语言包，主版本不高于 17，无需覆盖更新。"
}

# 语言包固定使用随包发布的补丁包，与脚本同目录，不再搜索下载目录中的 ZIP。
$languagePackage = Join-Path $PSScriptRoot 'VMware_17_zh_CN_补丁包.7z'
if (-not (Test-Path -LiteralPath $languagePackage -PathType Leaf)) {
    Skip-Package "未找到随包中文语言包补丁包：$languagePackage。请确认发布包完整后重试。"
}

# 优先使用 WinBox 随包 7-Zip，其次回退系统 PATH 中的 7z。
$sevenZipCandidates = @(
    (Join-Path $PSScriptRoot '..\..\bin\7zip\7z.exe')
)
$sevenZip = $sevenZipCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (-not $sevenZip) {
    $sevenZip = (Get-Command 7z.exe -ErrorAction SilentlyContinue).Source
}
if (-not $sevenZip) {
    Skip-Package "未找到 7-Zip（随包 bin\7zip\7z.exe 或 PATH 中的 7z.exe 均不可用）。请安装 7-Zip 后重试。"
}

$extractDirectory = Join-Path $Workspace ("vmware-language-" + [guid]::NewGuid().ToString('N'))
try {
    & $sevenZip x $languagePackage "-o$extractDirectory" -y | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "7-Zip 解压语言包失败（退出码 $LASTEXITCODE）：$languagePackage"
    }
    # 补丁包解压后为 zh_CN\ 目录下的三个语言文件；同时兼容平铺布局，最终只复制三个语言文件。
    $requiredFiles = @('vmappsdk-zh_CN.dll', 'vmui-zh_CN.dll', 'vmware.vmsg')
    $sourceRoot = Get-Item -LiteralPath $extractDirectory
    $nestedDirectory = Get-ChildItem -LiteralPath $extractDirectory -Directory -Recurse |
        Where-Object { $_.Name -ieq 'zh_CN' } |
        Select-Object -First 1
    if ($null -ne $nestedDirectory) {
        $sourceRoot = $nestedDirectory
    }
    # 随包补丁包内三个文件来源固定，先记录 SHA256，解压后逐文件校验，防止文件被篡改或损坏。
    $expectedHashes = @{
        'vmappsdk-zh_CN.dll' = '03b59ee53c2afb86b87788bb723c410b984893a13c3e7bd8cf334a877fbd07d1'
        'vmui-zh_CN.dll'     = '8f9b003ac4651121f1a5d401e5e1564dba6c43de1a3e10184a8fd2bf9698415a'
        'vmware.vmsg'        = '1abb3f1745b437b6489bb204bd9745decc112d6a0e3654537633491113c577e4'
    }
    $sourceFiles = @{}
    foreach ($requiredFile in $requiredFiles) {
        $sourceFile = Get-ChildItem -LiteralPath $sourceRoot.FullName -File -Filter $requiredFile |
            Select-Object -First 1
        if ($null -eq $sourceFile) {
            throw "语言包中缺少必要文件（$requiredFile）：$languagePackage"
        }
        $actualHash = (Get-FileHash -LiteralPath $sourceFile.FullName -Algorithm SHA256).Hash
        if ($actualHash -ne $expectedHashes[$requiredFile]) {
            throw "语言包文件校验失败（$requiredFile）：$languagePackage"
        }
        $sourceFiles[$requiredFile] = $sourceFile
    }

    $destination = Join-Path $VmwareDirectory 'messages\zh_CN'
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    foreach ($requiredFile in $requiredFiles) {
        Copy-Item -LiteralPath $sourceFiles[$requiredFile].FullName -Destination (Join-Path $destination $requiredFile) -Force
    }
    foreach ($requiredFile in $requiredFiles) {
        if (-not (Test-Path -LiteralPath (Join-Path $destination $requiredFile) -PathType Leaf)) {
            throw "未能复制语言文件到：$destination\$requiredFile"
        }
    }

    $preferencesDirectory = Join-Path "C:\Users\$UserName\AppData\Roaming" 'VMware'
    New-Item -ItemType Directory -Path $preferencesDirectory -Force | Out-Null
    $preferencesPath = Join-Path $preferencesDirectory 'preferences.ini'
    $preferences = if (Test-Path -LiteralPath $preferencesPath) { Get-Content -LiteralPath $preferencesPath -Raw } else { '' }
    if ($preferences -match '(?m)^pref\.locale\s*=.*$') {
        $preferences = [regex]::Replace($preferences, '(?m)^pref\.locale\s*=.*$', 'pref.locale = "zh_CN"')
    } else {
        $preferences += "`r`n" + 'pref.locale = "zh_CN"' + "`r`n"
    }
    Set-Content -LiteralPath $preferencesPath -Value $preferences -Encoding Default
    Remove-Item -LiteralPath $extractDirectory -Recurse -Force -ErrorAction SilentlyContinue
    Save-Note "已为 VMware ${VmwareVersion} 安装中文语言包（随包补丁包）"
    exit 0
} catch {
    Save-Note "中文语言包安装失败：$($_.Exception.Message)"
    exit 1
}
