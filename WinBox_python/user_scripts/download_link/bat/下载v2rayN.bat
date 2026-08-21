@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: Get v2rayN latest Windows archive download link.
:: Uses releases/latest redirect (not GitHub API) to avoid rate limit.

set "SOFTWARE_NAME=v2rayN"
set "GITHUB_OWNER=2dust"
set "GITHUB_REPO=v2rayN"
set "LATEST_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/latest"
set "RELEASE_PAGE=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases"

:: Architecture: v2rayN only has x64 version.
set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"
if /i not "%ARCH%"=="x86" if /i not "%ARCH%"=="x64" (
    set "ARCH=x64"
)
set "ASSET_NAME=v2rayN-windows-64.zip"

:: Follow releases/latest redirect and capture final URL (contains the tag).
:: -sL = silent + follow redirects; -w %%{url_effective} outputs the final URL.
for /f "delims=" %%a in ('"%WINBOX_CURL%" -k -sL -o nul -w %%{url_effective} %LATEST_URL% 2^>nul') do set "FINAL_URL=%%a"

if not defined FINAL_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "curl failed to follow releases/latest redirect"}
    exit /b 1
)

:: Extract tag from the final URL (e.g. .../releases/tag/v6.85) using PowerShell regex.
for /f "delims=" %%a in ('powershell -NoProfile -Command "$u='%FINAL_URL%';$m=[regex]::Match($u,'/releases/tag/([^/]+?)/?$');if($m.Success){Write-Output $m.Groups[1].Value}else{Write-Output ''}"') do set "TAG=%%a"

if not defined TAG (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "failed to extract tag from releases/latest redirect"}
    exit /b 1
)

:: Construct download URL directly from tag and asset name.
set "DL_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/download/!TAG!/%ASSET_NAME%"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!TAG!", "url": "!DL_URL!", "filename": "%ASSET_NAME%", "architecture": "%ARCH%", "source": "%RELEASE_PAGE%", "notes": "v2rayN !TAG!"}
exit /b 0
