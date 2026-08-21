@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: Get NaiveProxy latest Windows archive download link.
:: Uses releases/latest redirect (no API call) to avoid rate limiting.
:: Keep stdout as JSON only for WinBox parser.

set "SOFTWARE_NAME=NaiveProxy"
set "GITHUB_OWNER=klzgrad"
set "GITHUB_REPO=naiveproxy"
set "RELEASE_LATEST_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/latest"
set "RELEASE_PAGE=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases"

:: Architecture: prefer WinBox %1 argument.
set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"
if /i not "%ARCH%"=="x86" if /i not "%ARCH%"=="x64" (
    set "ARCH=x64"
)
if /i "%ARCH%"=="x64" (set "ARCH_SUFFIX=x64") else (set "ARCH_SUFFIX=x86")

:: Use HEAD request to get final redirect URL, extract tag from Location header.
:: curl -sI outputs headers; findstr extracts Location line; for loop parses tag.
for /f "tokens=2 delims=/" %%a in ('"%WINBOX_CURL%" -k -sI -o - "%RELEASE_LATEST_URL%" 2^>nul ^| findstr /i "Location:"') do (
    set "LOCATION_LINE=%%a"
)
:: Location is like: .../releases/tag/v126.0.0-1
:: Parse the last segment as tag name.
for /f "tokens=*" %%a in ('"%WINBOX_CURL%" -k -sI -L "%RELEASE_LATEST_URL%" 2^>nul ^| findstr /i "Location:"') do set "LOC=%%a"

:: Alternative: extract tag from redirect URL using curl -sL -w.
:: Simpler approach: use curl -sL to follow redirect and get final URL.
for /f "delims=" %%a in ('"%WINBOX_CURL%" -k -sL -o nul -w "%%{url_effective}" "%RELEASE_LATEST_URL%" 2^>nul') do set "FINAL_URL=%%a"

if not defined FINAL_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "releases/latest redirect failed"}
    exit /b 1
)

:: Extract tag from final URL: .../releases/tag/v126.0.0-1
for /f "delims=" %%a in ('powershell -NoProfile -Command "$u='%FINAL_URL%';$m=[regex]::Match($u,'/releases/tag/([^/]+?)/?$');if($m.Success){Write-Output $m.Groups[1].Value}else{Write-Output ''}"') do set "TAG=%%a"

if not defined TAG (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "missing tag_name from redirect url: %FINAL_URL%"}
    exit /b 1
)

:: Strip v prefix to match naive.exe -version output.
set "VER=!TAG!"
if "!VER:~0,1!"=="v" set "VER=!VER:~1!"
:: Strip trailing -N suffix to match naive.exe --version output.
for /f "tokens=1 delims=-" %%b in ("!VER!") do set "VER=%%b"

:: Construct filename and download URL using the tag.
set "FILENAME=naiveproxy-!TAG!-win-%ARCH_SUFFIX%.zip"
set "DL_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/download/!TAG!/!FILENAME!"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "!ARCH!", "source": "%RELEASE_PAGE%", "notes": "NaiveProxy !TAG!, unzip to get naive.exe."}
exit /b 0
