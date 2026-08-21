@echo off
chcp 65001 >nul
call "%~dp0bin\download_windows_monthly_update.bat" "Windows 11" "22H2" "x64" %*
exit /b %errorlevel%
