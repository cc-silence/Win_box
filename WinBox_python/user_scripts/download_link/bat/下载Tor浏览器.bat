@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: 获取 Tor 浏览器最新版本和 Windows 便携版下载链接
:: 输出 JSON 格式与 Python 脚本一致，供 WinBox 解析

set "SOFTWARE_NAME=Tor 浏览器"
set "DOWNLOAD_PAGE=https://www.torproject.org/download/languages/"

:: Tor 从 15.0 起已不再发布 32 位便携版，固定为 x86_64
set "ARCH=x86_64"

:: 下载页面 HTML
"%WINBOX_CURL%" -s -k -o "%TEMP%\tor_page.html" "%DOWNLOAD_PAGE%" 2>nul
if not exist "%TEMP%\tor_page.html" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法下载 Tor 浏览器下载页面"}
    exit /b 1
)

:: 提取便携版下载链接（用 PowerShell 正则提取，避免 BAT 解析 HTML 特殊字符的局限）
set "DL_URL="
for /f "usebackq delims=" %%a in (`powershell -NoProfile -Command "$t=Get-Content ($env:TEMP+'\tor_page.html') -Raw; $m=[regex]::Match($t,'https://dist\.torproject\.org/torbrowser/[\d.]+/tor-browser-windows-%ARCH%-portable-[\d.]+\.exe'); if($m.Success){Write-Output $m.Value}else{Write-Output ''}" 2^>nul`) do set "DL_URL=%%a"

if not defined DL_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法从 Tor 浏览器下载页面提取下载链接"}
    exit /b 1
)

:: 提取文件名
for %%f in ("!DL_URL!") do set "FILENAME=%%~nxf"

:: 提取版本号（文件名如 tor-browser-windows-x86_64-portable-15.0.17.exe，版本为第6段去掉扩展名）
set "VER=unknown"
for /f "tokens=6 delims=-" %%a in ("!FILENAME!") do set "VER_TEMP=%%a"
for %%f in ("!VER_TEMP!") do set "VER=%%~nf"

del /f /q "%TEMP%\tor_page.html" >nul 2>&1

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "%ARCH%", "source": "%DOWNLOAD_PAGE%", "notes": "Tor 浏览器官方直链。"}
exit /b 0
