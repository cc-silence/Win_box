@echo off
chcp 65001 >nul 2>&1
setlocal EnableExtensions DisableDelayedExpansion

set "SOFTWARE_NAME=VMware Workstation"
set "MAIN_OWNER=201853910"
set "MAIN_REPO=VMwareWorkstation"
set "TEMP_ROOT=%TEMP%\winbox-vmware-%RANDOM%%RANDOM%"
md "%TEMP_ROOT%" >nul 2>&1

call :resolve_latest "%MAIN_OWNER%" "%MAIN_REPO%" MAIN_TAG
if errorlevel 1 goto :fail
call :find_installer "%MAIN_TAG%" "" MAIN_URL MAIN_FILE
if errorlevel 1 goto :fail
set "VERSION=%MAIN_TAG%"
if "%VERSION:~0,1%"=="v" set "VERSION=%VERSION:~1%"
set "URL_25H2=https://github.com/%MAIN_OWNER%/%MAIN_REPO%/releases/download/25H2/VMware-Workstation-Full-25H2u1-25219725.exe"
set "FILE_25H2=VMware-Workstation-Full-25H2u1-25219725.exe"
set "URL_17=https://github.com/%MAIN_OWNER%/%MAIN_REPO%/releases/download/17.0/VMware-workstation-full-17.6.4-24832109.exe"
set "FILE_17=VMware-workstation-full-17.6.4-24832109.exe"
set "URL_16=https://github.com/%MAIN_OWNER%/%MAIN_REPO%/releases/download/16.0/VMware-workstation-full-16.2.5-20904516.exe"
set "FILE_16=VMware-workstation-full-16.2.5-20904516.exe"
set "URL_15=https://github.com/%MAIN_OWNER%/%MAIN_REPO%/releases/download/15.0/VMware-workstation-full-15.5.7-17171714.exe"
set "FILE_15=VMware-workstation-full-15.5.7-17171714.exe"

echo {"success":true,"name":"%SOFTWARE_NAME%","version":"%VERSION%","downloads":[{"url":"%MAIN_URL%","filename":"%MAIN_FILE%","name":"VMware Latest (%VERSION%)"},{"url":"%URL_25H2%","filename":"%FILE_25H2%","name":"VMware 25H2 (fixed 25H2u1)"},{"url":"%URL_17%","filename":"%FILE_17%","name":"VMware 17 (fixed)"},{"url":"%URL_16%","filename":"%FILE_16%","name":"VMware 16 (fixed 16.2.5)"},{"url":"%URL_15%","filename":"%FILE_15%","name":"VMware 15 (fixed 15.5.7)"}],"architecture":"x64","source":"https://github.com/%MAIN_OWNER%/%MAIN_REPO%/releases","notes":"Five VMware versions are available. VMware 15/16 registration is handled by the unified update script."}
set "EXIT_CODE=0"
rd /s /q "%TEMP_ROOT%" >nul 2>&1
exit /b %EXIT_CODE%

:resolve_latest
set "OWNER=%~1"
set "REPO=%~2"
set "OUTVAR=%~3"
"%WINBOX_CURL%" -k -sL -o nul -w "%%{url_effective}" "https://github.com/%OWNER%/%REPO%/releases/latest" > "%TEMP_ROOT%\latest.txt" 2>nul
set "FINAL_URL="
set /p FINAL_URL=<"%TEMP_ROOT%\latest.txt"
for /f "delims=" %%A in ('powershell -NoProfile -Command "$m=[regex]::Match($env:FINAL_URL,'/releases/tag/([^/]+?)/?$');if($m.Success){$m.Groups[1].Value}"') do set "TAG=%%A"
if not defined TAG exit /b 1
set "%OUTVAR%=%TAG%"
exit /b 0

:find_installer
set "TARGET_TAG=%~1"
set "PREFERRED=%~2"
set "URLVAR=%~3"
set "FILEVAR=%~4"
"%WINBOX_CURL%" -k -sL "https://github.com/%MAIN_OWNER%/%MAIN_REPO%/releases/tag/%TARGET_TAG%" > "%TEMP_ROOT%\release.html" 2>nul
for /f "delims=" %%A in ('powershell -NoProfile -Command "$h=[IO.File]::ReadAllText($env:TEMP_ROOT+'\release.html');$p='/'+[regex]::Escape($env:MAIN_OWNER)+'/'+[regex]::Escape($env:MAIN_REPO)+'/releases/download/'+[regex]::Escape($env:TARGET_TAG)+'/\S+?\.exe';$m=[regex]::Match($h,$p,[Text.RegularExpressions.RegexOptions]::IgnoreCase);if($m.Success){'https://github.com'+$m.Value}"') do set "FOUND_URL=%%A"
if not defined FOUND_URL exit /b 1
for %%F in ("%FOUND_URL%") do set "FOUND_FILE=%%~nxF"
set "%URLVAR%=%FOUND_URL%"
set "%FILEVAR%=%FOUND_FILE%"
exit /b 0

:fail
rd /s /q "%TEMP_ROOT%" >nul 2>&1
echo {"success":false,"name":"VMware Workstation","error":"Unable to resolve the VMware installer release."}
exit /b 1
