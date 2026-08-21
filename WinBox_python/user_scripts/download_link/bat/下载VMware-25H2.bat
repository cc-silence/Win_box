@echo off
chcp 65001 >nul 2>&1
setlocal EnableExtensions DisableDelayedExpansion

set "SOFTWARE_NAME=VMware Workstation 25H2"
set "MAIN_OWNER=201853910"
set "MAIN_REPO=VMwareWorkstation"
set "MAIN_TAG=25H2"
set "VERSION=25H2u1"

rem The fixed Release exposes this exact Windows 25H2u1 installer asset.
set "MAIN_FILE=VMware-Workstation-Full-25H2u1-25219725.exe"
set "MAIN_URL=https://github.com/%MAIN_OWNER%/%MAIN_REPO%/releases/download/%MAIN_TAG%/%MAIN_FILE%"

echo {"success":true,"name":"%SOFTWARE_NAME%","version":"%VERSION%","url":"%MAIN_URL%","filename":"%MAIN_FILE%","architecture":"x64","source":"https://github.com/%MAIN_OWNER%/%MAIN_REPO%/releases/tag/%MAIN_TAG%","notes":"Fixed VMware 25H2u1 installer only. Download third-party Chinese language packs through the separate WinBox item."}
exit /b 0
