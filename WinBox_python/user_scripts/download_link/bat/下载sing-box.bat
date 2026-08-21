@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: Get sing-box latest Windows archive download link.
:: Uses releases/latest redirect (not GitHub API) to avoid rate limit.

set "SOFTWARE_NAME=sing-box 内核"
set "GITHUB_OWNER=SagerNet"
set "GITHUB_REPO=sing-box"
set "LATEST_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/latest"
set "RELEASE_PAGE=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases"

:: Architecture detection
set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"
if /i not "%ARCH%"=="x86" if /i not "%ARCH%"=="x64" (
    set "ARCH=x64"
)
if /i "%ARCH%"=="x64" (set "ARCH_SUFFIX=amd64") else (set "ARCH_SUFFIX=386")

:: Follow releases/latest redirect using temp file (for /f in-clause does not capture curl -w output on some systems).
"%WINBOX_CURL%" -k -sL -o nul -w "%%{url_effective}" "%LATEST_URL%" > "%TEMP%\singbox_url.tmp" 2>nul
set /p FINAL_URL=<"%TEMP%\singbox_url.tmp"

if not defined FINAL_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "curl failed to follow releases/latest redirect"}
    exit /b 1
)

:: Extract tag from the final URL using PowerShell regex.
for /f "delims=" %%a in ('powershell -NoProfile -Command "$u='%FINAL_URL%';$m=[regex]::Match($u,'/releases/tag/([^/]+?)/?$');if($m.Success){Write-Output $m.Groups[1].Value}else{Write-Output ''}"') do set "TAG=%%a"

:: Clean up temp file
del "%TEMP%\singbox_url.tmp" 2>nul

if not defined TAG (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "failed to extract tag from releases/latest redirect: %FINAL_URL%"}
    exit /b 1
)

:: Strip v prefix for filename (asset uses sing-box-1.13.14-windows-amd64.zip).
set "VER=!TAG!"
if "!VER:~0,1!"=="v" set "VER=!VER:~1!"

set "FILENAME=sing-box-!VER!-windows-!ARCH_SUFFIX!.zip"
set "DL_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/download/!TAG!/!FILENAME!"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!TAG!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "!ARCH!", "source": "%RELEASE_PAGE%", "notes": "sing-box !TAG!"}
exit /b 0
