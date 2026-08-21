@echo off
chcp 65001 >nul
call "%~dp0bin\download_windows_monthly_update.bat" "Windows 10" "1809" "x64" %*
exit /b %errorlevel%
