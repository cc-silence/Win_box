@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: Get GOST latest Windows archive download link.
:: Uses releases/latest redirect (no API call) to avoid rate limiting.
:: Keep stdout as JSON only for WinBox parser.

set "SOFTWARE_NAME=GOST 内核"
set "GITHUB_OWNER=go-gost"
set "GITHUB_REPO=gost"
set "LATEST_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/latest"
set "RELEASE_PAGE=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases"

:: Architecture: prefer WinBox %1 argument.
set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"
if /i not "%ARCH%"=="x86" if /i not "%ARCH%"=="x64" (
    set "ARCH=x64"
)
if /i "%ARCH%"=="x64" (set "ARCH_SUFFIX=amd64") else (set "ARCH_SUFFIX=386")

:: Follow releases/latest redirect and capture final URL (contains the tag).
for /f "delims=" %%a in ('"%WINBOX_CURL%" -k -sL -o nul -w "%%{url_effective}" "%LATEST_URL%" 2^>nul') do set "FINAL_URL=%%a"

if not defined FINAL_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "curl failed to follow releases/latest redirect"}
    exit /b 1
)

:: Extract tag from the final URL using PowerShell regex.
for /f "delims=" %%a in ('powershell -NoProfile -Command "$u='%FINAL_URL%';$m=[regex]::Match($u,'/releases/tag/([^/]+?)/?$');if($m.Success){Write-Output $m.Groups[1].Value}else{Write-Output ''}"') do set "TAG=%%a"

if not defined TAG (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "failed to extract tag from releases/latest redirect: %FINAL_URL%"}
    exit /b 1
)

:: Strip v prefix for filename and version (asset uses gost_3.2.6_windows_amd64.zip).
set "VER=!TAG!"
if "!VER:~0,1!"=="v" set "VER=!VER:~1!"

:: Construct filename and download URL using the tag.
set "FILENAME=gost_!VER!_windows_%ARCH_SUFFIX%.zip"
set "DL_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/download/!TAG!/!FILENAME!"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "!ARCH!", "source": "%RELEASE_PAGE%", "notes": "GOST !VER!, unzip to get gost.exe."}
exit /b 0
\r\n
