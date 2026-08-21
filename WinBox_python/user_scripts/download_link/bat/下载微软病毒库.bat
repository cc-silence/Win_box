@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: Get Microsoft Windows Defender offline virus definition update package.
:: WinBox 内置 curl 逐跳读取 Location，避免 -L 在 go.microsoft.com 重定向链上卡住。

set "SOFTWARE_NAME=virus definitions"

set "ARCH=%~1"
if not defined ARCH (
    set "ARCH=x64"
    if "%PROCESSOR_ARCHITECTURE%"=="x86" if not defined PROCESSOR_ARCHITEW6432 set "ARCH=x86"
)

set "CURL_PATH=%WINBOX_CURL%"
if not defined CURL_PATH goto :curl_missing
if not exist "%CURL_PATH%" goto :curl_missing

if /i "%ARCH%"=="x64" (
    set "FILENAME=mpam-fe64.exe"
    set "START_URL=https://go.microsoft.com/fwlink/?LinkID=121721&arch=x64"
) else (
    set "FILENAME=mpam-fe32.exe"
    set "START_URL=https://go.microsoft.com/fwlink/?LinkID=121721&arch=x86"
)

call :read_redirect "%START_URL%" FIRST_URL
if not defined FIRST_URL goto :redirect_failed
call :read_redirect "%FIRST_URL%" SECOND_URL
if not defined SECOND_URL goto :redirect_failed

if /i "!SECOND_URL:~0,4!"=="http" (
    set "FINAL_URL=!SECOND_URL!"
) else (
    set "FINAL_URL=https://definitionupdates.microsoft.com!SECOND_URL!"
)

set "VERSION=latest"
echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "%VERSION%", "url": "!FINAL_URL!", "filename": "%FILENAME%", "architecture": "%ARCH%", "source": "https://www.microsoft.com/en-us/wds/definitions", "notes": "Microsoft Windows Defender offline virus definitions (%ARCH%), via fwlink redirect."}
exit /b 0

:read_redirect
set "%~2="
set "HEADER_FILE=%TEMP%\winbox_defender_%RANDOM%%RANDOM%.headers"
"%CURL_PATH%" -k -sS --max-time 25 --max-redirs 0 -D "%HEADER_FILE%" -o NUL "%~1" 2>nul
if errorlevel 1 goto :read_redirect_cleanup
for /f "tokens=1,* delims=:" %%a in ('findstr /i /r "^Location:" "%HEADER_FILE%"') do set "LOCATION=%%b"
for /f "tokens=*" %%a in ("!LOCATION!") do set "LOCATION=%%a"
if defined LOCATION set "%~2=!LOCATION!"

:read_redirect_cleanup
del "%HEADER_FILE%" >nul 2>&1
set "LOCATION="
goto :eof

:curl_missing
echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "未检测到 WinBox 内置 curl 环境"}
exit /b 1

:redirect_failed
echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法通过 WinBox 内置 curl 解析 Microsoft fwlink 重定向"}
exit /b 1
