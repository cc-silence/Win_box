@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: Get Xray-core latest Windows archive download link.
:: Uses releases/latest redirect (not GitHub API) to avoid rate limit.

set "SOFTWARE_NAME=Xray 内核"
set "GITHUB_OWNER=XTLS"
set "GITHUB_REPO=Xray-core"
set "LATEST_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/latest"
set "RELEASE_PAGE=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases"

:: 架构检测：优先使用 WinBox 传入的 %1，否则自动检测
set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"
if /i "%ARCH%"=="x64" (
    set "ARCH_NUM=64"
) else if /i "%ARCH%"=="x86" (
    set "ARCH_NUM=32"
) else (
    :: %1 无效或未传参，自动检测
    set "ARCH=x64"
    set "ARCH_NUM=64"
    if "%PROCESSOR_ARCHITECTURE%"=="x86" if not defined PROCESSOR_ARCHITEW6432 (
        set "ARCH=x86"
        set "ARCH_NUM=32"
    )
)

:: Read releases/latest redirect Location header. This avoids GitHub API rate limit.
"%WINBOX_CURL%" -k -sI "%LATEST_URL%" > "%TEMP%\xray_headers.txt" 2>nul
if not exist "%TEMP%\xray_headers.txt" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "curl failed to read releases/latest redirect"}
    exit /b 1
)

:: Extract tag from final URL (e.g. .../releases/tag/v26.3.27).
set "FINAL_URL="
for /f "tokens=2 delims= " %%i in ('findstr /i "^Location:" "%TEMP%\xray_headers.txt"') do set "FINAL_URL=%%i"
set "TAG=!FINAL_URL:*releases/tag/=!"
del /f /q "%TEMP%\xray_headers.txt" >nul 2>&1

if not defined TAG (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "failed to extract tag from releases/latest redirect"}
    exit /b 1
)

set "FILENAME=Xray-windows-!ARCH_NUM!.zip"
set "DL_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/download/!TAG!/!FILENAME!"
set "VERSION=!TAG!"
if "!VERSION:~0,1!"=="v" set "VERSION=!VERSION:~1!"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VERSION!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "!ARCH!", "source": "%RELEASE_PAGE%", "notes": "Xray 内核 !TAG!，下载后解压得到 xray.exe。"}
exit /b 0
