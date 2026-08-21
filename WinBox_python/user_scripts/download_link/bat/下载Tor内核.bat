@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: 获取 Tor 内核（Expert Bundle）最新版本和 Windows 下载链接
:: 输出 JSON 格式与 Python 脚本一致，供 WinBox 解析

set "SOFTWARE_NAME=Tor 内核"
set "DOWNLOAD_PAGE=https://www.torproject.org/download/languages/"
set "ARCHIVE_HOST=https://archive.torproject.org"

:: Tor 从 15.0 起已不再发布 32 位 Expert Bundle，固定为 x86_64
set "ARCH=x86_64"

:: 下载页面 HTML
"%WINBOX_CURL%" -s -k -o "%TEMP%\tor_page.html" "%DOWNLOAD_PAGE%" 2>nul
if not exist "%TEMP%\tor_page.html" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法下载 Tor 浏览器下载页面"}
    exit /b 1
)

:: 提取便携版 exe 下载链接以获取版本号
set "DL_URL="
for /f "usebackq delims=" %%a in (`powershell -NoProfile -Command "$t=Get-Content ($env:TEMP+'\tor_page.html') -Raw; $m=[regex]::Match($t,'https://dist\.torproject\.org/torbrowser/[\d.]+/tor-browser-windows-%ARCH%-portable-[\d.]+\.exe'); if($m.Success){Write-Output $m.Value}else{Write-Output ''}" 2^>nul`) do set "DL_URL=%%a"

if not defined DL_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法从 Tor 浏览器下载页面提取版本号"}
    exit /b 1
)

:: 从 exe 文件名提取版本号（如 tor-browser-windows-x86_64-portable-15.0.17.exe → 15.0.17）
for %%f in ("!DL_URL!") do set "FILENAME=%%~nxf"
set "VER=unknown"
for /f "tokens=6 delims=-" %%a in ("!FILENAME!") do set "VER_TEMP=%%a"
for %%f in ("!VER_TEMP!") do set "VER=%%~nf"

:: 构造 Expert Bundle 下载 URL
set "EXPERT_FILENAME=tor-expert-bundle-windows-%ARCH%-!VER!.tar.gz"
set "EXPERT_URL=%ARCHIVE_HOST%/tor-package-archive/torbrowser/!VER!/tor-expert-bundle-windows-%ARCH%-!VER!.tar.gz"

del /f /q "%TEMP%\tor_page.html" >nul 2>&1

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "!EXPERT_URL!", "filename": "!EXPERT_FILENAME!", "architecture": "x64", "source": "%DOWNLOAD_PAGE%", "notes": "Tor Expert Bundle x86_64，从 archive.torproject.org 官方归档获取。"}
exit /b 0
