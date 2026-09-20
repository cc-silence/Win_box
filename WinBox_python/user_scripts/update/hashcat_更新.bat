@echo off
setlocal enabledelayedexpansion
if /i "%~1"=="--winbox-self-test" (
    if exist "%~dp0..\..\bin\7zip\7z.exe" (
        echo {"success":true,"self_test":true}
        exit /b 0
    )
    echo {"success":false,"error":"WinBox bundled 7-Zip is missing"}
    exit /b 1
)
rem hashcat one-click update for WinBox (custom_script strategy).
rem Args: %1=package(7z) %2=install_dir(unused) %3=target_dir(unused) %4=name %5=work_dir
rem Only files needed for 22000/2500 are kept into bin\hashcat (about 35MB
rem instead of ~400MB full package); Linux .so/docs/tools are skipped.
rem NOTE: keep-list below is a whitelist. When hashcat adds new required
rem dirs/modules in a future release, extend the list or the trimmed
rem install will miss files (the existence gate after copy will fail loudly).
set "PACKAGE=%~1"
set "SOFTWARE_NAME=%~4"
if not defined SOFTWARE_NAME set "SOFTWARE_NAME=hashcat"
set "WORK_DIR=%~5"
if "!WORK_DIR!"=="." set "WORK_DIR="
if not defined WORK_DIR set "WORK_DIR=%LOCALAPPDATA%\WinBox\update-work\hashcat_%RANDOM%%RANDOM%"
if not exist "%PACKAGE%" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "package not found"}
    exit /b 1
)
set "SEVEN_ZIP=%~dp0..\..\bin\7zip\7z.exe"
if not exist "!SEVEN_ZIP!" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "bundled 7-Zip missing"}
    exit /b 1
)
set "TARGET=%~dp0..\..\bin\hashcat"
if not exist "!WORK_DIR!\" md "!WORK_DIR!" >nul 2>nul
"!SEVEN_ZIP!" x -y "!PACKAGE!" -O"!WORK_DIR!\hc" >nul 2>nul
if !errorlevel! neq 0 (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "extract failed"}
    exit /b 1
)
set "SRC="
echo [hashcat] extract done
for /d %%D in ("!WORK_DIR!\hc\hashcat-*") do if not defined SRC set "SRC=%%D"
if not defined SRC (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "unexpected archive layout"}
    exit /b 1
)
if not exist "!TARGET!\" md "!TARGET!" >nul 2>nul
copy /y "!SRC!\hashcat.exe" "!TARGET!\" >nul 2>nul
copy /y "!SRC!\hashcat.bin" "!TARGET!\" >nul 2>nul
copy /y "!SRC!\hashcat.hcstat2" "!TARGET!\" >nul 2>nul
for %%D in (bridges charsets masks tunings rules OpenCL) do (
    if not exist "!TARGET!\%%D\" md "!TARGET!\%%D" >nul 2>nul
    xcopy "!SRC!\%%D" "!TARGET!\%%D\" /e /i /y >nul 2>nul
)
if not exist "!TARGET!\modules\" md "!TARGET!\modules" >nul 2>nul
copy /y "!SRC!\modules\module_00000.dll" "!TARGET!\modules\" >nul 2>nul
copy /y "!SRC!\modules\module_22000.dll" "!TARGET!\modules\" >nul 2>nul
copy /y "!SRC!\modules\module_02500.dll" "!TARGET!\modules\" >nul 2>nul
echo [hashcat] files copied
rem Existence gate: a missing file (e.g. eaten by AV mid-copy) must fail here,
rem --version alone cannot prove the trimmed install is complete.
for %%F in ("!TARGET!\hashcat.exe" "!TARGET!\hashcat.bin" "!TARGET!\hashcat.hcstat2" "!TARGET!\modules\module_00000.dll" "!TARGET!\modules\module_22000.dll" "!TARGET!\modules\module_02500.dll") do (
    if not exist %%F (
        echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "missing file after copy"}
        exit /b 1
    )
)
for %%D in (bridges charsets masks tunings rules OpenCL) do (
    if not exist "!TARGET!\%%D\" (
        echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "missing dir after copy"}
        exit /b 1
    )
)
"!TARGET!\hashcat.exe" --version >nul 2>nul
if !errorlevel! neq 0 (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "hashcat self check failed"}
    exit /b 1
)
echo [%SOFTWARE_NAME%] updated, trimmed for 22000/2500.
exit /b 0
