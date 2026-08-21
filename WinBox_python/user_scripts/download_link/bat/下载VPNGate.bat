@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: 获取 VPN Gate 客户端最新版本和下载链接

set "SOFTWARE_NAME=VPN Gate"
set "DOWNLOAD_PAGE=https://www.vpngate.net/cn/download.aspx"

:: 下载页面 HTML
"%WINBOX_CURL%" -s -k -o "%TEMP%\vpngate_page.html" "%DOWNLOAD_PAGE%" 2>nul
if not exist "%TEMP%\vpngate_page.html" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法下载 VPN Gate 下载页面"}
    exit /b 1
)

:: 提取下载链接
set "DL_URL="
for /f "tokens=*" %%a in ('findstr /i /r "download.vpngate.jp.*client.*zip" "%TEMP%\vpngate_page.html" 2^>nul') do (
    set "LINE=%%a"
    for /f "tokens=2 delims==" %%b in ("!LINE!") do (
        set "URL=%%~b"
        set "URL=!URL:"=!"
        set "URL=!URL: =!"
        if "!URL:~0,4!"=="http" (
            set "DL_URL=!URL!"
        )
    )
)

if not defined DL_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法从 VPN Gate 下载页面提取下载链接"}
    exit /b 1
)

:: 提取文件名
for %%f in ("!DL_URL!") do set "FILENAME=%%~nxf"

:: 提取版本号
set "VER=unknown"
for /f "tokens=2 delims=-" %%a in ("!FILENAME!") do set "VER=%%a"

del /f /q "%TEMP%\vpngate_page.html" >nul 2>&1

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "x86", "source": "%DOWNLOAD_PAGE%", "notes": "VPN Gate 官网直链。"}
exit /b 0
