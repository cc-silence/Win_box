@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion
set "SOFTWARE_NAME=无界"
set "DOWNLOAD_URL=https://github.com/wujieliulan/download/raw/master/u.exe"
set "FILENAME=u.exe"
set "VERSION=latest"
set "FORUM_URL=https://raw.githubusercontent.com/wujieliulan/forum/master/README.md"
set "CURL_PATH=%WINBOX_CURL%"
set "README_FILE=%TEMP%\winbox_wujie_%RANDOM%%RANDOM%.md"
set "VERSION_FILE=%TEMP%\winbox_wujie_%RANDOM%%RANDOM%.txt"

:: 仅允许内置 curl 联网；PowerShell 解析器只读取本地 README 文件。
if not defined CURL_PATH goto :output
if not exist "%CURL_PATH%" goto :output
"%CURL_PATH%" -k -sL --max-time 25 -o "%README_FILE%" "%FORUM_URL%" 2>nul
if errorlevel 1 goto :cleanup
if not exist "%README_FILE%" goto :cleanup

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0get_wujie_version.ps1" "%README_FILE%" > "%VERSION_FILE%" 2>nul
if errorlevel 1 goto :cleanup
for /f "usebackq delims=" %%v in ("%VERSION_FILE%") do set "VERSION=%%v"

:cleanup
del "%README_FILE%" "%VERSION_FILE%" >nul 2>&1

:output
echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "%VERSION%", "url": "%DOWNLOAD_URL%", "filename": "%FILENAME%", "architecture": "x86", "source": "https://github.com/wujieliulan/forum", "notes": "无界 %VERSION%，直接下载 u.exe。"}
exit /b 0
