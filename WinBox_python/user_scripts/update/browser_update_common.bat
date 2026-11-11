@echo off
set "SEVENZIP=%~dp0..\..\bin\7zip\7z.exe"
if not exist "%SEVENZIP%" set "SEVENZIP="
if not defined SEVENZIP for /f "delims=" %%Z in ('where 7z.exe 2^>nul') do if not defined SEVENZIP set "SEVENZIP=%%Z"
if not defined SEVENZIP (echo WinBox 7-Zip is missing. & exit /b 1)
set "WINBOX_SUPPORT=%~dp0browser_update_support.ps1"
if not exist "%WINBOX_SUPPORT%" (echo Browser update support is missing. & exit /b 1)
if /i "%~1"=="--winbox-self-test" goto self_test
set "WINBOX_PACKAGE=%~f1"
if not exist "%WINBOX_PACKAGE%" (echo Download package is missing: %~1 & exit /b 1)
set "WINBOX_WORK_DIR=%~5"
if "%WINBOX_WORK_DIR%"=="." set "WINBOX_WORK_DIR="
if not defined WINBOX_WORK_DIR set "WINBOX_WORK_DIR=%LOCALAPPDATA%\WinBox\update-work\%WINBOX_BROWSER_KIND%_%RANDOM%%RANDOM%"
for %%W in ("%WINBOX_WORK_DIR%") do set "WINBOX_WORK_DIR=%%~fW"
if not exist "%WINBOX_WORK_DIR%\" md "%WINBOX_WORK_DIR%"
if not exist "%WINBOX_WORK_DIR%\" (echo Cannot create update workspace. & exit /b 1)
set "BACKUP_DIR=%WINBOX_WORK_DIR%\bookmark-backup"
set "BACKUP_BOOKMARK_DIR=%BACKUP_DIR%"
set "WINBOX_SED=%WINBOX_WORK_DIR%\tools\sed.exe"
exit /b 0
:self_test
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%WINBOX_SUPPORT%" -Action Check
if errorlevel 1 exit /b 1
echo {"success":true,"self_test":true}
exit /b 0