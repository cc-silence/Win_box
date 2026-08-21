@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"
if /i not "%ARCH%"=="x64" if /i not "%ARCH%"=="x86" set "ARCH=x64"

call "%~dp0下载Windows更新.bat" "Windows 10 1607" "%ARCH%"
exit /b %errorlevel%
