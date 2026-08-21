@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: Get Geph (迷雾通) latest Windows setup download link.
:: Fetches homepage HTML and extracts the download URL by regex.

set "SOFTWARE_NAME=迷雾通"
set "HOME_PAGE=https://geph.io/zhs/"

:: Architecture (迷雾通 installer does not distinguish).
set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"

:: Fetch homepage HTML, follow redirects, skip SSL verification.
"%WINBOX_CURL%" -k -sL -o "%TEMP%\geph_page.html" "%HOME_PAGE%" 2>nul
if not exist "%TEMP%\geph_page.html" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "curl failed to fetch homepage"}
    exit /b 1
)
for %%i in ("%TEMP%\geph_page.html") do if %%~zi EQU 0 (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "homepage HTML is empty (SSL/network issue)"}
    exit /b 1
)

:: Extract the download URL.
set "DL_URL="
for /f "tokens=*" %%a in ('findstr /r "dl\.geph\.io.*windows-stable.*geph-windows-setup\.exe" "%TEMP%\geph_page.html" 2^>nul') do (
    set "LINE=%%a"
    set LINE=!LINE:"=!
    for /f "tokens=2 delims==" %%b in ("!LINE!") do (
        set "URL=%%b"
        set "URL=!URL: =!
        if "!URL:~0,4!"=="http" set "DL_URL=!URL!"
    )
)
del /f /q "%TEMP%\geph_page.html" >nul 2>&1

if not defined DL_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法在首页找到下载链接"}
    exit /b 1
)

:: Extract version and filename from URL.
for %%f in ("!DL_URL!") do set "FILENAME=%%~nxf"
for /f "tokens=5 delims=/" %%a in ("!DL_URL!") do set "VER=%%a"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "x64", "source": "%HOME_PAGE%", "notes": "迷雾通官网直链。"}
exit /b 0
