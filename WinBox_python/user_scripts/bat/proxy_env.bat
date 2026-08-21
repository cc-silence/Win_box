@echo off
setlocal EnableExtensions

set "DEFAULT_PROXY=http://127.0.0.1:1081"
set "ACTION=%~1"
set "PROXY_URL=%~2"

if "%ACTION%"=="" goto menu
if /I "%ACTION%"=="on" goto arg_on
if /I "%ACTION%"=="off" goto arg_off
if /I "%ACTION%"=="status" goto arg_status
goto usage

:arg_on
call :enable "%PROXY_URL%"
goto end

:arg_off
call :disable
goto end

:arg_status
call :status
goto end

:menu
cls
echo ================================
echo   WinBox Proxy Env Switch
echo ================================
echo.
echo Default proxy: %DEFAULT_PROXY%
echo.
echo 1. Enable proxy env
echo 2. Disable proxy env
echo 3. Show status
echo 4. Exit
echo.
choice /C 1234 /N /M "Choose: "
if errorlevel 4 goto end
if errorlevel 3 goto menu_status
if errorlevel 2 goto menu_disable
if errorlevel 1 goto menu_enable
goto menu

:menu_enable
echo.
set "INPUT_PROXY="
set /P "INPUT_PROXY=Proxy URL, press Enter for default %DEFAULT_PROXY%: "
if "%INPUT_PROXY%"=="" set "INPUT_PROXY=%DEFAULT_PROXY%"
call :enable "%INPUT_PROXY%"
echo.
pause
goto menu

:menu_disable
call :disable
echo.
pause
goto menu

:menu_status
call :status
echo.
pause
goto menu

:enable
set "TARGET_PROXY=%~1"
if "%TARGET_PROXY%"=="" set "TARGET_PROXY=%DEFAULT_PROXY%"

echo.
echo Enabling user proxy environment variables: %TARGET_PROXY%

setx HTTP_PROXY "%TARGET_PROXY%" >nul
setx HTTPS_PROXY "%TARGET_PROXY%" >nul
setx http_proxy "%TARGET_PROXY%" >nul
setx https_proxy "%TARGET_PROXY%" >nul

call :notify
echo Done. Restart WinBox / PowerShell / CMD to inherit the new values.
exit /b

:disable
echo.
echo Disabling user proxy environment variables...

reg delete "HKCU\Environment" /v HTTP_PROXY /f >nul 2>nul
reg delete "HKCU\Environment" /v HTTPS_PROXY /f >nul 2>nul
reg delete "HKCU\Environment" /v http_proxy /f >nul 2>nul
reg delete "HKCU\Environment" /v https_proxy /f >nul 2>nul
reg delete "HKCU\Environment" /v ALL_PROXY /f >nul 2>nul
reg delete "HKCU\Environment" /v all_proxy /f >nul 2>nul

call :notify
echo Done. Restart WinBox / PowerShell / CMD to clear inherited old values.
exit /b

:status
echo.
echo [Current process]
echo HTTP_PROXY=%HTTP_PROXY%
echo HTTPS_PROXY=%HTTPS_PROXY%
echo http_proxy=%http_proxy%
echo https_proxy=%https_proxy%
echo ALL_PROXY=%ALL_PROXY%
echo all_proxy=%all_proxy%
echo.
echo [Current user]
reg query "HKCU\Environment" /v HTTP_PROXY 2>nul
reg query "HKCU\Environment" /v HTTPS_PROXY 2>nul
reg query "HKCU\Environment" /v http_proxy 2>nul
reg query "HKCU\Environment" /v https_proxy 2>nul
reg query "HKCU\Environment" /v ALL_PROXY 2>nul
reg query "HKCU\Environment" /v all_proxy 2>nul
exit /b

:notify
powershell -NoProfile -ExecutionPolicy Bypass -Command "$signature='[DllImport(\"user32.dll\", SetLastError=true, CharSet=CharSet.Auto)] public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, UIntPtr wParam, string lParam, uint fuFlags, uint uTimeout, out UIntPtr lpdwResult);'; Add-Type -MemberDefinition $signature -Name NativeMethods -Namespace Win32; $result=[UIntPtr]::Zero; [Win32.NativeMethods]::SendMessageTimeout([IntPtr]0xffff, 0x1A, [UIntPtr]::Zero, 'Environment', 2, 5000, [ref]$result) | Out-Null" >nul 2>nul
exit /b

:usage
echo Usage:
echo   %~nx0
echo   %~nx0 on
echo   %~nx0 on http://127.0.0.1:1081
echo   %~nx0 off
echo   %~nx0 status
echo.
echo Run without arguments to choose from menu.
goto end

:end
endlocal
