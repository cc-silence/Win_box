@echo off
setlocal
chcp 936 >nul 2>&1
set "sid_bootlog=%TEMP%\WinBox-SID-bootstrap-%RANDOM%-%RANDOM%.log"
set "sid_ps=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "sid_ps=%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%sid_ps%" (
    echo Windows PowerShell is missing. No SID changes performed. > "%sid_bootlog%"
    type "%sid_bootlog%"
    echo Log: "%sid_bootlog%"
    pause
    exit /b 1
)
"%sid_ps%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0change_sid.ps1" %* 2> "%sid_bootlog%"
set "sid_result=%errorlevel%"
for %%L in ("%sid_bootlog%") do if %%~zL GTR 0 (
    type "%sid_bootlog%"
    echo Startup log: "%sid_bootlog%"
)
pause
exit /b %sid_result%
