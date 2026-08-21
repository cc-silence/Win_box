@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

set "SOFTWARE_NAME=Privoxy"
set "SOURCE_PAGE=https://www.privoxy.org/sf-download-mirror/Win32/"
set "DOWNLOAD_HOST=https://www.privoxy.org/sf-download-mirror/Win32"

set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"
if /i not "%ARCH%"=="x86" if /i not "%ARCH%"=="x64" (
    set "ARCH=x64"
)

set "TMP_HTML=%TEMP%\privoxy_index_%RANDOM%_%RANDOM%.html"
set "TMP_VERSION=%TEMP%\privoxy_version_%RANDOM%_%RANDOM%.txt"

"%WINBOX_CURL%" -k -sL "%SOURCE_PAGE%" > "%TMP_HTML%" 2>nul
if errorlevel 1 (
    if exist "%TMP_HTML%" del /q "%TMP_HTML%" >nul 2>nul
    if exist "%TMP_VERSION%" del /q "%TMP_VERSION%" >nul 2>nul
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "failed to fetch Privoxy directory page"}
    exit /b 1
)

powershell -NoProfile -Command "$html = Get-Content -LiteralPath '%TMP_HTML%' -Raw; $m = [regex]::Matches($html, 'href=\"(\d+\.\d+\.\d+(?:-\d+)?)/\"'); if ($m.Count) { $v = @($m | ForEach-Object { $_.Groups[1].Value }); Set-Content -LiteralPath '%TMP_VERSION%' -Value $v[-1] -NoNewline }" >nul 2>nul

if exist "%TMP_VERSION%" (
    set /p VERSION=<"%TMP_VERSION%"
)

if exist "%TMP_HTML%" del /q "%TMP_HTML%" >nul 2>nul
if exist "%TMP_VERSION%" del /q "%TMP_VERSION%" >nul 2>nul

if not defined VERSION (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "failed to locate latest Privoxy version"}
    exit /b 1
)

set "FILENAME=privoxy_%VERSION%.zip"
set "DL_URL=%DOWNLOAD_HOST%/%VERSION%/%FILENAME%"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "%VERSION%", "url": "%DL_URL%", "filename": "%FILENAME%", "architecture": "x86", "source": "%SOURCE_PAGE%", "notes": "Privoxy official Win32 zip package; extract and use directly."}
exit /b 0
