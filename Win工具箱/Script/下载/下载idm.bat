@echo off
chcp 936 >nul
call "%~dp0bin\download_official_installer.bat" "IDM" "x64" %*
exit /b %errorlevel%
