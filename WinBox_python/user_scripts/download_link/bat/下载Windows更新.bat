@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

if /i "%~1"=="--winbox-self-test" (
    echo {"success": true, "name": "Windows Update BAT", "self_test": true}
    exit /b 0
)

rem Windows Update Catalog downloader. curl performs requests; PowerShell parses local HTML only.

set "VERSION=%~1"
set "ARCH=%~2"

if not defined VERSION (
    echo {"success": false, "error": "Missing Windows version parameter."}
    exit /b 1
)

if not defined ARCH set "ARCH=x64"
if /i not "%ARCH%"=="x64" if /i not "%ARCH%"=="x86" set "ARCH=x64"

set "CURL_PATH=%WINBOX_CURL%"
set "CATALOG_SEARCH=https://www.catalog.update.microsoft.com/Search.aspx"
set "CATALOG_DIALOG=https://www.catalog.update.microsoft.com/DownloadDialog.aspx"
set "SEARCH_FILE=%TEMP%\winbox_catalog_%RANDOM%%RANDOM%.html"
set "GUID_FILE=%TEMP%\winbox_catalog_%RANDOM%%RANDOM%.txt"
set "POST_FILE=%TEMP%\winbox_catalog_%RANDOM%%RANDOM%.post"
set "DIALOG_FILE=%TEMP%\winbox_catalog_%RANDOM%%RANDOM%.html"
set "RESULT_FILE=%TEMP%\winbox_catalog_%RANDOM%%RANDOM%.json"
set "SUPPORT_FILE=%TEMP%\winbox_catalog_%RANDOM%%RANDOM%.html"

set "GUID_PS1=%~dp0get_windows_update_guid.ps1"
set "POST_PS1=%~dp0get_windows_update_post_body.ps1"
set "RESULT_PS1=%~dp0get_windows_update_result.ps1"
set "RELEASE_PS1=%~dp0check_windows_update_release.ps1"

if not defined CURL_PATH goto :curl_missing
if not exist "%CURL_PATH%" goto :curl_missing
if not exist "%GUID_PS1%" goto :script_missing
if not exist "%POST_PS1%" goto :script_missing
if not exist "%RESULT_PS1%" goto :script_missing
if not exist "%RELEASE_PS1%" goto :script_missing

rem Restrict the Catalog search to Security Updates to avoid OOB candidates.
set "QUERY=%VERSION% %ARCH% Cumulative Update Security Updates"
call :search_catalog "%QUERY%"
if not defined GUID goto :no_update

"%CURL_PATH%" -k -sS --max-time 40 -o "%SUPPORT_FILE%" "https://support.microsoft.com/help/%KB:KB=%" 2>nul
if errorlevel 1 goto :release_not_regular
for %%F in ("%SUPPORT_FILE%") do if %%~zF EQU 0 goto :release_not_regular
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%RELEASE_PS1%" "%SUPPORT_FILE%" "%KB%" >nul 2>nul
if errorlevel 1 goto :release_not_regular

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%POST_PS1%" "%GUID%" > "%POST_FILE%" 2>nul
if errorlevel 1 goto :parse_failed
for %%F in ("%POST_FILE%") do if %%~zF EQU 0 goto :parse_failed
"%CURL_PATH%" -k -sS --max-time 40 -X POST -H "Content-Type: application/x-www-form-urlencoded" --data-binary @"%POST_FILE%" -o "%DIALOG_FILE%" "%CATALOG_DIALOG%" 2>nul
if errorlevel 1 goto :network_failed
for %%F in ("%DIALOG_FILE%") do if %%~zF EQU 0 goto :network_failed

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%RESULT_PS1%" "%DIALOG_FILE%" "%VERSION%" "%ARCH%" "%KB%" > "%RESULT_FILE%" 2>nul
if errorlevel 1 goto :parse_failed
for %%F in ("%RESULT_FILE%") do if %%~zF EQU 0 goto :parse_failed
type "%RESULT_FILE%"
call :cleanup
exit /b 0

:search_catalog
set "GUID="
del "%SEARCH_FILE%" "%GUID_FILE%" >nul 2>&1
"%CURL_PATH%" -k -sS --max-time 40 -G --data-urlencode "q=%~1" -o "%SEARCH_FILE%" "%CATALOG_SEARCH%" 2>nul
if errorlevel 1 goto :eof
for %%F in ("%SEARCH_FILE%") do if %%~zF EQU 0 goto :eof
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%GUID_PS1%" "%SEARCH_FILE%" "%VERSION%" "%ARCH%" > "%GUID_FILE%" 2>nul
if errorlevel 1 goto :eof
for /f "usebackq tokens=1,2 delims=|" %%g in ("%GUID_FILE%") do (
    set "GUID=%%g"
    set "KB=%%h"
)
goto :eof

:curl_missing
echo {"success": false, "name": "%VERSION% Monthly Update", "error": "WinBox bundled curl was not found."}
call :cleanup
exit /b 1

:script_missing
echo {"success": false, "name": "%VERSION% Monthly Update", "error": "A required helper script is missing from this directory."}
call :cleanup
exit /b 1

:network_failed
echo {"success": false, "name": "%VERSION% Monthly Update", "error": "WinBox curl could not reach Microsoft Update Catalog."}
call :cleanup
exit /b 1

:no_update
echo {"success": false, "name": "%VERSION% Monthly Update", "error": "No matching Microsoft Update Catalog entry was found."}
call :cleanup
exit /b 1

:parse_failed
echo {"success": false, "name": "%VERSION% Monthly Update", "error": "Microsoft Update Catalog response could not be parsed."}
call :cleanup
exit /b 1

:release_not_regular
echo {"success": false, "name": "%VERSION% Monthly Update", "error": "Catalog candidate is not a verified regular monthly KB release."}
call :cleanup
exit /b 1

:cleanup
del "%SEARCH_FILE%" "%GUID_FILE%" "%POST_FILE%" "%DIALOG_FILE%" "%RESULT_FILE%" "%SUPPORT_FILE%" >nul 2>&1
goto :eof
