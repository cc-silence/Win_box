@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: Get Hysteria latest Windows executable download link.
:: Uses releases/latest redirect (no API call) to avoid rate limiting.
:: Hysteria tag has an app/ prefix (app/v2.x.x), filename is a single exe.
:: Keep stdout as JSON only for WinBox parser.

set "SOFTWARE_NAME=Hysteria 内核"
set "GITHUB_OWNER=apernet"
set "GITHUB_REPO=hysteria"
set "LATEST_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/latest"
set "RELEASE_PAGE=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases"

:: Architecture: prefer WinBox %1 argument.
set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"
if /i not "%ARCH%"=="x86" if /i not "%ARCH%"=="x64" (
    set "ARCH=x64"
)
if /i "%ARCH%"=="x64" (set "ARCH_SUFFIX=amd64") else (set "ARCH_SUFFIX=386")

:: Follow releases/latest redirect using a temp file
:: (for /f in-clause does not capture curl -w output on some systems).
"%WINBOX_CURL%" -k -sL -o nul -w "%%{url_effective}" "%LATEST_URL%" > "%TEMP%\hysteria_url.tmp" 2>nul
set /p FINAL_URL=<"%TEMP%\hysteria_url.tmp"

if not defined FINAL_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "curl failed to follow releases/latest redirect"}
    exit /b 1
)

:: Extract tag from the final URL using PowerShell regex.
:: Hysteria tag contains a slash (app/v2.12.1), so use .+ to match both segments.
for /f "delims=" %%a in ('powershell -NoProfile -Command "$u='%FINAL_URL%';$m=[regex]::Match($u,'/releases/tag/(.+?)/?$');if($m.Success){Write-Output $m.Groups[1].Value}else{Write-Output ''}"') do set "TAG=%%a"

:: Clean up temp file
del "%TEMP%\hysteria_url.tmp" 2>nul

if not defined TAG (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "failed to extract tag from releases/latest redirect: %FINAL_URL%"}
    exit /b 1
)

:: Strip app/ and v prefix for the version number (hysteria.exe version prints 2.12.1).
set "VER=!TAG!"
set "VER=!VER:app/=!"
if "!VER:~0,1!"=="v" set "VER=!VER:~1!"

:: Construct filename and download URL using the tag.
set "FILENAME=hysteria-windows-%ARCH_SUFFIX%.exe"
set "DL_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/download/!TAG!/!FILENAME!"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "!ARCH!", "source": "%RELEASE_PAGE%", "notes": "Hysteria !VER!, single exe, no unzip needed."}
exit /b 0
