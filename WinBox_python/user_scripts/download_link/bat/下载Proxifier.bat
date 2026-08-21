@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

set "SOFTWARE_NAME=Proxifier"
set "SOURCE_PAGE=https://www.proxifier.com/download/"
set "DOWNLOAD_URL=https://www.proxifier.com/download/ProxifierPE.zip"

set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"
if /i not "%ARCH%"=="x86" if /i not "%ARCH%"=="x64" (
    set "ARCH=x64"
)

set "VERSION=4.14"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "%VERSION%", "url": "%DOWNLOAD_URL%", "filename": "ProxifierPE.zip", "architecture": "%ARCH%", "source": "%SOURCE_PAGE%", "notes": "Proxifier Windows portable trial zip; supports x86 and x64."}
exit /b 0
