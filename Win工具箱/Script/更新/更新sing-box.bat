:版本:01
@ECHO OFF
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\sing-box*.zip" "%userprofile%\Desktop\" /r /y >nul 2>nul
CD %userprofile%\Desktop
title %~n0 & color 0a
MODE con: COLS=60 lines=28
ECHO.
IF NOT EXIST "sing-box*.zip" ECHO 桌面上没有可更新的sing-box内核安装包， &ECHO. &ECHO 请把“sing-box*.zip”复制到桌面上并重新操作…… &timeout /t 10 &exit

IF EXIST "C:\software\v2rayN" (
    SET Process=v2rayN.exe
    CALL :KillProcess
    SET Process=sing-box.exe
    CALL :KillProcess
    if not exist "C:\software\v2rayN\bin\sing_box\" md "C:\software\v2rayN\bin\sing_box\" >nul 2>nul
    "C:\Program Files\7-Zip\7z.exe" e -y "sing-box*.zip" -O"C:\software\v2rayN\bin\sing_box\" -r >nul && FOR /F "delims=" %%d IN ('dir /s /b /ad "C:\software\v2rayN\bin\sing_box\" ^| sort /r') DO rd "%%d" >nul
    ECHO v2rayN中的sing-box内核已更新……
timeout /t 1 >nul
ren "C:\software\simproxy\proxy\singbox\sing-box.exe" singbox.exe >nul 2>nul
    ECHO SimProxy中的sing-box内核已更新……
) ELSE (
    ECHO 没有安装v2rayN
)

IF EXIST "C:\software\simproxy" (
    SET Process=sing-box.exe
    CALL :KillProcess
    if not exist "C:\software\simproxy\proxy\singbox\" md "C:\software\simproxy\proxy\singbox\" >nul 2>nul
    "C:\Program Files\7-Zip\7z.exe" e -y "sing-box*.zip" -O"C:\software\simproxy\proxy\singbox\" -r >nul && FOR /F "delims=" %%d IN ('dir /s /b /ad "C:\software\simproxy\proxy\singbox\" ^| sort /r') DO rd "%%d" >nul
    ECHO SimProxy中的sing-box内核已更新……
) ELSE (
    ECHO 没有安装SimProxy
)

DEL /q sing-box*.zip
timeout /t 2 >nul

:: 防火墙放行simproxy中singbox
pushd %~dp0
(
echo :addrule
echo @echo off
echo pushd %%~dp0
echo color 0a ^& MODE con: COLS=60 lines=28
echo netsh advfirewall firewall show rule name="C:\software\simproxy\proxy\singbox\singbox.exe" ^>nul 2^>nul ^|^| ^( 
echo 	reg query "HKU\S-1-5-19\Environment" ^>nul 2^>nul ^|^| ^(
echo 		Mshta VBScript:CreateObject^^("Shell.Application"^^^).Shellexecute^^^("%~dp0addrule.bat","goto :allowzym","","runas",1^^^)^^(Window.Close^^^) ^& goto :eof
echo 	^)
echo 	netsh advfirewall firewall add rule name="C:\software\simproxy\proxy\singbox\singbox.exe" program="C:\software\simproxy\proxy\singbox\singbox.exe" profile=public dir=out action=allow enable=yes
echo 	exit
echo ^)
echo exit /b
) >%~dp0addrule.bat

call %~dp0addrule.bat
timeout /t 1 >nul
del /q %~dp0addrule.bat
echo.
echo sing-box内核已更新完成，5秒后自动退出
ECHO.
timeout /t 4
exit /b


:KillProcess
REM --------------------关闭进程 开始--------------------
ECHO.
:CheckProcess
tasklist | find /i "%Process%" >nul && goto NoQuitProcess & goto KillProcessOver
:NoQuitProcess
echo 请关闭所有FQ软件再更新，请按任意键继续
pause >nul
exit
:KillProcessOver
ECHO.
REM --------------------关闭进程 结束--------------------
goto :eof