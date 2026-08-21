@echo off
chcp 65001 >nul 2>&1
setlocal EnableExtensions DisableDelayedExpansion

set "SOFTWARE_NAME=VMware Workstation Chinese Language Pack"
set "OWNER=Hermione027"
set "REPOSITORY=VMware-Workstation-Pro-25H2-zh_CN"
set "TEMP_ROOT=%TEMP%\winbox-vmware-language-%RANDOM%%RANDOM%"
md "%TEMP_ROOT%" >nul 2>&1

"%WINBOX_CURL%" -k -sL -o nul -w "%%{url_effective}" "https://github.com/%OWNER%/%REPOSITORY%/releases/latest" > "%TEMP_ROOT%\latest.txt" 2>nul
set "FINAL_URL="
set /p FINAL_URL=<"%TEMP_ROOT%\latest.txt"
for /f "delims=" %%A in ('powershell -NoProfile -Command "$m=[regex]::Match($env:FINAL_URL,'/releases/tag/([^/]+?)/?$');if($m.Success){$m.Groups[1].Value}"') do set "TAG=%%A"
if not defined TAG goto :fail

"%WINBOX_CURL%" -k -sL "https://raw.githubusercontent.com/%OWNER%/%REPOSITORY%/main/README.md" > "%TEMP_ROOT%\README.md" 2>nul
for /f "delims=" %%A in ('powershell -NoProfile -Command "$m=[regex]::Matches([IO.File]::ReadAllText($env:TEMP_ROOT+'\README.md'),'VMware-Workstation-Pro-([0-9A-Za-z]+)');$v=@($m|ForEach-Object {$_.Groups[1].Value}|Sort-Object -Unique);if($v.Count){$v -join '+'}"') do set "COMPATIBILITY=%%A"
if not defined COMPATIBILITY goto :fail

set "FILE=VMware-Workstation-zh_CN-%COMPATIBILITY%--%TAG%.zip"
set "URL=https://github.com/%OWNER%/%REPOSITORY%/releases/download/%TAG%/zh_CN.zip"
echo {"success":true,"name":"%SOFTWARE_NAME%","version":"%TAG%","url":"%URL%","filename":"%FILE%","architecture":"x64","source":"https://github.com/%OWNER%/%REPOSITORY%/releases/tag/%TAG%","notes":"Third-party language pack. The filename records README-declared compatible VMware versions for safe installation during VMware update."}
rd /s /q "%TEMP_ROOT%" >nul 2>&1
exit /b 0

:fail
rd /s /q "%TEMP_ROOT%" >nul 2>&1
echo {"success":false,"name":"%SOFTWARE_NAME%","error":"Unable to resolve the third-party language pack release."}
exit /b 1
