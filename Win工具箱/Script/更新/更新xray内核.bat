:版本:01
@ECHO OFF
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\Xray-windows*.zip" "%userprofile%\Desktop\" /r /y >nul 2>nul
CD %userprofile%\Desktop
title %~n0 & color 0a
MODE con: COLS=60 lines=28
ECHO.
IF NOT EXIST "Xray-windows*.zip" ECHO 桌面上没有可更新的xray内核安装包， &ECHO. &ECHO 请把“Xray-windows*.zip”复制到桌面上并重新操作…… &timeout /t 10 &exit

IF EXIST "C:\software\Qv2ray" (
    SET Process=qv2ray.exe
    CALL :KillProcess
    SET Process=xray.exe
    CALL :KillProcess
if not exist "C:\Software\Qv2ray\config\vcore\xray" md C:\Software\Qv2ray\config\vcore\xray" >nul 2>nul
    MOVE /y "C:\software\Qv2ray\config\vcore\xray\config.json" "C:\software\" >NUL 2>nul
    "C:\Program Files\7-Zip\7z.exe" x -y "Xray-windows*.zip" -O"C:\software\Qv2ray\config\vcore\xray" >nul
    MOVE /y "C:\software\config.json" "C:\software\Qv2ray\config\vcore\xray" >nul 2>nul
    ECHO Qv2ray中的Xray内核已更新……
) ELSE (
    ECHO 没有安装Qv2ray
)

IF EXIST "C:\software\v2rayN" (
    SET Process=v2rayN.exe
    CALL :KillProcess
    SET Process=xray.exe
    CALL :KillProcess
    if not exist "C:\software\v2rayN\bin\Xray\" md "C:\software\v2rayN\bin\Xray\" >nul 2>nul
    "C:\Program Files\7-Zip\7z.exe" x -y "Xray-windows*.zip" -O"C:\software\v2rayN\bin\Xray\" >NUL
    ECHO v2rayN中的Xray内核已更新……
) ELSE (
    ECHO 没有安装v2rayN
)

IF EXIST "C:\software\simproxy" (
    SET Process=xray.exe
    CALL :KillProcess
    "C:\Program Files\7-Zip\7z.exe" x -y "Xray-windows*.zip" -O"C:\software\simproxy\proxy\xray\" >NUL
    ECHO SimProxy中的Xray内核已更新……
) ELSE (
    ECHO 没有安装SimProxy
)

DEL /q Xray-windows*.zip
echo.
echo xray内核已更新完成，5秒后自动退出
ECHO.
timeout /t 5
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