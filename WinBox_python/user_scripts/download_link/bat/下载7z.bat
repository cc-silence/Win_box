@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

set "SOFTWARE_NAME=7-Zip"
set "HOME_PAGE=https://www.7-zip.org/"
set "ARCH=x64"
if "%PROCESSOR_ARCHITECTURE%"=="x86" if not defined PROCESSOR_ARCHITEW6432 set "ARCH=x86"
"%WINBOX_CURL%" -s -k -o "%TEMP%\7z_page.html" "%HOME_PAGE%" 2>nul
if not exist "%TEMP%\7z_page.html" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法下载 7-Zip 官网页面"}
    exit /b 1
)

set "PS_OUT=%TEMP%\7z_result.txt"
del /f /q "%PS_OUT%" >nul 2>&1

set "ARCH=%ARCH%"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0get_7z_url.ps1" >"%PS_OUT%" 2>nul

set "RAW_URL="
if exist "%PS_OUT%" (
    set /p RAW_URL=<"%PS_OUT%"
)

if not defined RAW_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法从 7-Zip 官网提取下载链接"}
    exit /b 1
)

if "!RAW_URL:~0,4!"=="http" (
    set "DL_URL=!RAW_URL!"
) else (
    set "DL_URL=https://www.7-zip.org/!RAW_URL!"
)

for %%f in ("!DL_URL!") do set "FILENAME=%%~nxf"

:: 从文件名提取版本号，例如 7z2602-x64.exe → 2602 → 26.02
set "VER=unknown"
set "FNAME=!FILENAME!"
set "FNAME=!FNAME:7z=!"
for /f "tokens=1 delims=-." %%a in ("!FNAME!") do set "RAWVER=%%a"
if defined RAWVER (
    if "!RAWVER!" NEQ "!FILENAME!" (
        set "MAJOR=!RAWVER:~0,2!"
        set "MINOR=!RAWVER:~2,2!"
        set "VER=!MAJOR!.!MINOR!"
    )
)
del /f /q "%TEMP%\7z_page.html" >nul 2>&1
del /f /q "%PS_OUT%" >nul 2>&1
echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "%ARCH%", "source": "%HOME_PAGE%", "notes": "7-Zip 官网直链。"}
exit /b 0
