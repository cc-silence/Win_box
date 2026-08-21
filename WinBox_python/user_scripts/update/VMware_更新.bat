@echo off
chcp 936 >nul 2>&1
setlocal EnableExtensions EnableDelayedExpansion

set "INSTALLER=%~1"
set "INSTALLER_NAME=%~nx1"
set "VMWARE_VERSION="
set "VMWARE_PART="
set "VMWARE_BUILD="
for /f "tokens=3,4,5 delims=-" %%A in ("%INSTALLER_NAME%") do (
    set "VMWARE_PART=%%A"
    set "VMWARE_VERSION=%%B"
    set "VMWARE_BUILD=%%C"
)
if /i not "%VMWARE_PART%"=="Full" set "VMWARE_VERSION="
if defined VMWARE_BUILD set "VMWARE_BUILD=!VMWARE_BUILD:.exe=!"
set "SERIAL_NUMBER="
if /i "!VMWARE_VERSION:~0,3!"=="16." set "SERIAL_NUMBER=UV3TU-4AGD0-080WP-PPPNC-WARUA"
if /i "!VMWARE_VERSION:~0,3!"=="15." set "SERIAL_NUMBER=AY7DR-DCX83-48E2Y-WMPQG-MUR90"
set "WORKSPACE=%~5"
if not defined WORKSPACE set "WORKSPACE=%TEMP%\WinBox-VMware"
set "NOTE_FILE=%WORKSPACE%\winbox-update-note.txt"
set "MSI_LOG=%WORKSPACE%\VMware-msi-install.log"
set "DIAGNOSTIC_LOG=%WORKSPACE%\VMware-preinstall-diagnostics.txt"
if not exist "%INSTALLER%" (
    exit /b 1
)
if not exist "%WORKSPACE%" md "%WORKSPACE%" >nul 2>&1
del /q "%NOTE_FILE%" >nul 2>&1
del /q "%MSI_LOG%" >nul 2>&1
set "PREVIOUS_VMWARE_EXE="
if exist "C:\Program Files\VMware\VMware Workstation\vmware.exe" set "PREVIOUS_VMWARE_EXE=C:\Program Files\VMware\VMware Workstation\vmware.exe"
if exist "C:\Program Files (x86)\VMware\VMware Workstation\vmware.exe" set "PREVIOUS_VMWARE_EXE=C:\Program Files (x86)\VMware\VMware Workstation\vmware.exe"
:: Registry fallback for a non-standard VMware installation path
if not defined PREVIOUS_VMWARE_EXE (
    powershell.exe -NoProfile -Command "Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*','HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*' -EA SilentlyContinue | Where {$_.DisplayName -match 'VMware Workstation'} | Select -First 1 | ForEach {if($_.InstallLocation -and (Test-Path ($_.InstallLocation+'\vmware.exe'))){$_.InstallLocation+'\vmware.exe'}}" > "%TEMP%\winbox_vmware_exe.txt" 2>nul
    for /f "usebackq delims=" %%X in ("%TEMP%\winbox_vmware_exe.txt") do set "PREVIOUS_VMWARE_EXE=%%X"
    del "%TEMP%\winbox_vmware_exe.txt" 2>nul
)
set "PREVIOUS_FILE_VERSION="
if defined PREVIOUS_VMWARE_EXE for /f "usebackq delims=" %%I in (`powershell.exe -NoProfile -Command "$p=$env:PREVIOUS_VMWARE_EXE;if(Test-Path -LiteralPath $p){(Get-Item -LiteralPath $p).VersionInfo.FileVersion}"`) do set "PREVIOUS_FILE_VERSION=%%I"
set "DOWNGRADE_BLOCKED="
if defined PREVIOUS_FILE_VERSION for /f "usebackq delims=" %%I in (`powershell.exe -NoProfile -Command "$target=[regex]::Match($env:VMWARE_VERSION,'^\d+').Value;$installed=[regex]::Match($env:PREVIOUS_FILE_VERSION,'^\d+').Value;if($target -and $installed -and [int]$target -lt [int]$installed){'1'}"`) do set "DOWNGRADE_BLOCKED=%%I"
call :build_installer_args
(
    echo VMware preinstall diagnostics
    echo Installer: %INSTALLER%
    echo Installer name: %INSTALLER_NAME%
    echo Parsed version: %VMWARE_VERSION%
    echo Expected build: %VMWARE_BUILD%
    echo Existing version: %PREVIOUS_FILE_VERSION%
    echo User: %USERNAME%
    echo Computer: %COMPUTERNAME%
    echo.
    echo [VMware processes]
    tasklist /fi "IMAGENAME eq vmware.exe"
    tasklist /fi "IMAGENAME eq vmware-authd.exe"
    tasklist /fi "IMAGENAME eq vmware-vmx.exe"
    tasklist /fi "IMAGENAME eq vmware-hostd.exe"
    tasklist /fi "IMAGENAME eq vmnat.exe"
    tasklist /fi "IMAGENAME eq vmnetdhcp.exe"
    echo.
    echo [VMware services]
    sc query VMAuthdService
    sc query VMnetDHCP
    sc query VMnetNat
    echo.
    echo [Windows Installer service]
    sc query msiserver
) >"%DIAGNOSTIC_LOG%" 2>&1

if not defined VMWARE_BUILD (
    >"%NOTE_FILE%" echo VMware installer filename does not contain a supported build number: %INSTALLER_NAME%
    exit /b 1
)
if "!DOWNGRADE_BLOCKED!"=="1" (
    >"%NOTE_FILE%" echo VMware downgrade is blocked. Installed: !PREVIOUS_FILE_VERSION! ; selected: !VMWARE_VERSION! build !VMWARE_BUILD!. VMware Workstation cannot safely downgrade in place. Keep the installed version, or use the VMware cleanup tool and then install the older version.
    exit /b 1
)

call :run_installer
if "!INSTALL_EXIT!"=="3010" (
    >"%NOTE_FILE%" echo VMware installation completed. Restart Windows to finish applying the update.
    exit /b 3010
)
if "!INSTALL_EXIT!"=="1641" (
    >"%NOTE_FILE%" echo VMware installation completed. Windows restart was requested by the installer.
    exit /b 1641
)
if not "!INSTALL_EXIT!"=="0" (
    set "HCMON_FAILURE=0"
    if "!INSTALL_EXIT!"=="1603" if exist "%MSI_LOG%" (
        findstr /i /c:"CustomAction VM_InstallHcmon" "%MSI_LOG%" >nul
        if not errorlevel 1 set "HCMON_FAILURE=1"
    )
    if "!HCMON_FAILURE!"=="1" (
        >"%NOTE_FILE%" echo VMware 15.5.7 installation failed while installing its hcmon USB host-monitor driver. This is not caused by an old VMware installation. MSI log: %MSI_LOG% ; diagnostics: %DIAGNOSTIC_LOG%
    ) else (
        >"%NOTE_FILE%" echo VMware installer failed, exit code: !INSTALL_EXIT!. MSI log: %MSI_LOG% ; diagnostics: %DIAGNOSTIC_LOG%
    )
    exit /b !INSTALL_EXIT!
)
set "VMWARE_DIR="
for /l %%I in (1,1,15) do (
    if exist "C:\Program Files\VMware\VMware Workstation\vmware.exe" set "VMWARE_DIR=C:\Program Files\VMware\VMware Workstation"
    if exist "C:\Program Files (x86)\VMware\VMware Workstation\vmware.exe" set "VMWARE_DIR=C:\Program Files (x86)\VMware\VMware Workstation"
    if defined VMWARE_DIR goto :vmware_found
    timeout /t 2 /nobreak >nul
)
>"%NOTE_FILE%" echo VMware installation finished but vmware.exe was not found.
exit /b 1

:vmware_found
set "VMWARE_EXE=%VMWARE_DIR%\vmware.exe"
set "INSTALLED_FILE_VERSION="
for /f "usebackq delims=" %%I in (`powershell.exe -NoProfile -Command "$p=$env:VMWARE_EXE;if(Test-Path -LiteralPath $p){(Get-Item -LiteralPath $p).VersionInfo.FileVersion}"`) do set "INSTALLED_FILE_VERSION=%%I"
echo(!INSTALLED_FILE_VERSION! | findstr /i /c:"!VMWARE_BUILD!" >nul
if errorlevel 1 (
    >"%NOTE_FILE%" echo VMware installer returned success, but the installed build does not match. Expected: !VMWARE_BUILD! ; found: !INSTALLED_FILE_VERSION! ; MSI log: %MSI_LOG% ; diagnostics: %DIAGNOSTIC_LOG%
    exit /b 1
)
set "REAL_USER="
for /f "tokens=1 delims=> " %%I in ('quser 2^>nul ^| find /i "console"') do set "REAL_USER=%%I"
if not defined REAL_USER set "REAL_USER=%USERNAME%"

where powershell.exe >nul 2>&1
if errorlevel 1 (
    >"%NOTE_FILE%" echo PowerShell is unavailable; Chinese language package was skipped.
) else (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0VMware_ÓïÑÔ°ü°²×°.ps1" "%INSTALLER%" "%VMWARE_DIR%" "%REAL_USER%" "%WORKSPACE%" "%VMWARE_VERSION%"
    if errorlevel 1 exit /b !ERRORLEVEL!
)

if not exist "C:\ProgramData\VMware\VMware Workstation" md "C:\ProgramData\VMware\VMware Workstation" >nul 2>&1
(
    echo ..encoding = "GBK"
    echo prefvmx.minVmMemPct = "50"
    echo priority.grabbed = "high"
    echo installerDefaults.dataCollectionEnabled = "FALSE"
    echo tools.upgrade.policy = "manual"
)>"C:\ProgramData\VMware\VMware Workstation\config.ini"
(
    echo.
    echo.printers.enabled = "FALSE"
)>"C:\ProgramData\VMware\VMware Workstation\settings.ini"

pushd "%VMWARE_DIR%" >nul 2>&1
if exist "vnetlib.exe" (
    start /wait "" vnetlib -- remove adapter vmnet1 >nul 2>&1
    start /wait "" vnetlib -- remove dhcp vmnet1 >nul 2>&1
    start /wait "" vnetlib -- remove nat vmnet1 >nul 2>&1
    start /wait "" vnetlib -- remove adapter vmnet8 >nul 2>&1
    start /wait "" vnetlib -- remove dhcp vmnet8 >nul 2>&1
    start /wait "" vnetlib -- remove nat vmnet8 >nul 2>&1
)
popd >nul 2>&1

netsh advfirewall firewall show rule name="VMware Authd Service" >nul 2>&1 && (
    netsh advfirewall firewall set rule name="VMware Authd Service" new program="%VMWARE_DIR%\vmware-authd.exe" profile=domain dir=in action=block enable=yes >nul 2>&1
    netsh advfirewall firewall set rule name="VMware Authd Service" new program="%VMWARE_DIR%\vmware-authd.exe" profile=private dir=in action=block enable=yes >nul 2>&1
    netsh advfirewall firewall set rule name="VMware Authd Service" new program="%VMWARE_DIR%\vmware-authd.exe" profile=public dir=in action=block enable=yes >nul 2>&1
) || (
    netsh advfirewall firewall add rule name="VMware Authd Service" dir=in program="%VMWARE_DIR%\vmware-authd.exe" action=block profile=domain,private,public enable=yes >nul 2>&1
)

start "" "%VMWARE_DIR%\vmware.exe"
exit /b 0

:build_installer_args
set "INSTALLER_V_ARGS=/qn REBOOT=ReallySuppress eulas_agreed=1 datacollection=0 autosoftwareupdate=0 /L*v ""%MSI_LOG%"""
if defined SERIAL_NUMBER set "INSTALLER_V_ARGS=/qn REBOOT=ReallySuppress eulas_agreed=1 serialnumber=!SERIAL_NUMBER! datacollection=0 autosoftwareupdate=0 /L*v ""%MSI_LOG%"""
exit /b

:run_installer
"%INSTALLER%" /s /v"!INSTALLER_V_ARGS!"
set "INSTALL_EXIT=!ERRORLEVEL!"
exit /b
