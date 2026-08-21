@echo off
setlocal EnableExtensions

set "POWER_SCRIPT=%~dp0VMware_Uninstall_Repair.ps1"
if not exist "%POWER_SCRIPT%" (
    echo.
    echo Repair script is missing:
    echo %POWER_SCRIPT%
    pause
    exit /b 1
)

cls
echo.
echo VMware Workstation Cleanup
echo.
echo This will stop VMware services, remove VMnet adapters,
echo and rename the VMware Workstation install folder as a backup.
echo User virtual machines, DriverStore, ProgramData, and registry are not deleted.
echo.
echo Type Y then press Enter to start cleanup.
echo Type N then press Enter to cancel.
set "CONFIRM="
set /p "CONFIRM=Your choice [Y/N]: "
if /i not "%CONFIRM%"=="Y" (
    echo Cleanup cancelled.
    pause
    exit /b 0
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList '-NoExit','-NoProfile','-ExecutionPolicy','Bypass','-File','%POWER_SCRIPT%','-Mode','ForceCleanup','-ConfirmForceCleanup'"
if errorlevel 1 (
    echo.
    echo Unable to request administrator permission.
    pause
    exit /b 1
)

echo.
echo An administrator PowerShell window was requested.
echo Keep that window open until cleanup finishes.
pause
exit /b 0
