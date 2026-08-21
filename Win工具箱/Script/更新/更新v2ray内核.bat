:版本:01
@ECHO OFF
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\v2ray-windows*.zip" "%userprofile%\Desktop\" /r /y >nul 2>nul
CD %userprofile%\Desktop
title %~n0 & color 0a
MODE con: COLS=60 lines=28
ECHO.
IF NOT EXIST "v2ray-windows*.zip" ECHO 桌面上没有可更新的v2ray安装包， &ECHO. &ECHO 请把“v2ray-windows*.zip”复制到桌面上并重新操作…… &timeout /t 10 &exit

IF EXIST "C:\Software\Qv2ray" (
    SET Process=qv2ray.exe
    CALL :KillProcess
    SET Process=v2ray.exe
    CALL :KillProcess
    SET Process=v2ctl.exe
    CALL :KillProcess
if not exist "C:\Software\Qv2ray\config\vcore\v2ray" md C:\Software\Qv2ray\config\vcore\v2ray" >nul 2>nul
    MOVE /y "C:\Software\Qv2ray\config\vcore\v2ray\config.json" "C:\Software\" >NUL 2>nul
    "C:\Program Files\7-Zip\7z.exe" x -y "v2ray-windows*.zip" -O"C:\Software\Qv2ray\config\vcore\v2ray" >nul 2>nul
    MOVE /y "C:\Software\config.json" "C:\Software\Qv2ray\config\vcore\v2ray" >nul 2>nul
    ECHO Qv2ray中的v2ray内核已更新……
) ELSE (
    ECHO 没有安装Qv2ray,不会更新Qv2ray中的内核
)

IF EXIST "C:\Software\v2rayN" (
    SET Process=v2rayN.exe
    CALL :KillProcess
    SET Process=v2ray.exe
    CALL :KillProcess
    SET Process=v2ctl.exe
    CALL :KillProcess
if not exist "C:\Software\v2rayN\bin\v2fly_v5" md "C:\Software\v2rayN\bin\v2fly_v5" >nul 2>nul
    "C:\Program Files\7-Zip\7z.exe" x -y "v2ray-windows*.zip" -O"C:\Software\v2rayN\bin\v2fly_v5" >NUL
    ECHO v2rayN中的v2ray内核已更新……
) ELSE (
    ECHO 没有安装v2rayN
)

IF EXIST "C:\Software\simproxy" (
    SET Process=v2ray.exe
    CALL :KillProcess
    SET Process=v2ctl.exe
    CALL :KillProcess
    "C:\Program Files\7-Zip\7z.exe" x -y "v2ray-windows*.zip" -O"C:\Software\simproxy\proxy\v2ray\" >NUL
    ECHO SimProxy中的v2ray内核已更新……
) ELSE (
    ECHO 没有安装SimProxy
)

DEL /q v2ray-windows*.zip
ECHO.
echo V2ray内核已更新完成，5秒后自动退出
echo.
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