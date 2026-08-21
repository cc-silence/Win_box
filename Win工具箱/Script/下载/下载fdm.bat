@echo off
chcp 936 >nul
set "ARCH=x64"
if "%PROCESSOR_ARCHITECTURE%"=="x86" if not defined PROCESSOR_ARCHITEW6432 set "ARCH=x86"
set "FORCE_PROXY=1"
call "%~dp0bin\download_official_installer.bat" "FDM" "%ARCH%" %*
exit /b %errorlevel%
