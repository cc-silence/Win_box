@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: 获取自由门 (Freegate) 最新版本压缩包下载链接。
:: 通过 GitHub Web 页面列出 files/ 目录，本地解析最新 zip，不调用 GitHub API。

set "SOFTWARE_NAME=自由门"
set "OWNER=freegate-release"
set "REPO=website"
set "TREE_URL=https://github.com/%OWNER%/%REPO%/tree/gh-pages/files"
set "DL_HOST=https://github.com/%OWNER%/%REPO%/raw/gh-pages/files"
set "UA=Mozilla/5.0 (Windows NT 10.0; Win64; x64)"

:: 使用 WinBox curl 获取公开目录页，PowerShell 只解析本地 HTML。
"%WINBOX_CURL%" -s -k -L -A "%UA%" "%TREE_URL%" > "%TEMP%\fg_contents.html" 2>nul

if not exist "%TEMP%\fg_contents.html" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法访问 GitHub 文件目录页"}
    exit /b 1
)

:: 用 PowerShell 解析 HTML 链接，按 fg 后数字版本排序。
set "PS_SCRIPT=try { $h=[IO.File]::ReadAllText('%TEMP%\fg_contents.html'); $z=[regex]::Matches($h,'/blob/gh-pages/files/(fg\d+[A-Za-z]*\.zip)') | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique; if($z) { $z | Sort-Object { [int]([regex]::Match($_,'\d+').Value) } -Descending | Select-Object -First 1 } else { 'NO_MATCH' } } catch { 'ERR: '+$_.Exception.Message }"

set "FILENAME="
for /f "usebackq delims=" %%n in (`powershell -NoProfile -Command "& { %PS_SCRIPT% }"`) do set "FILENAME=%%n"

del /f /q "%TEMP%\fg_contents.html" >nul 2>&1

:: 检查是否有错误前缀
echo !FILENAME! | findstr /i "^ERR:" >nul
if !errorlevel! equ 0 (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "!FILENAME!"}
    exit /b 1
)

if not defined FILENAME (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "未找到匹配的自由门版本"}
    exit /b 1
)

if "!FILENAME!"=="NO_MATCH" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "未找到匹配的自由门版本"}
    exit /b 1
)

set "DL_URL=%DL_HOST%/%FILENAME%"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "latest", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "x86", "source": "https://github.com/%OWNER%/%REPO%", "notes": "自由门 GitHub 直链，需解压得到 fg.exe。"}
exit /b 0
