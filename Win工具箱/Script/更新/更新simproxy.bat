:版本:01
@ECHO OFF
set date0=%date:~5,2%%date:~8,2%
CD %userprofile%\Desktop
title %~n0 & color 0a
MODE con: COLS=60 lines=28
echo.
echo 正在更新simproxy软件，请稍候...
ECHO.
IF NOT EXIST "simprox*.7z" ECHO 桌面上没有可更新的simproxy程序包，请把“simproxy.7z”复制到桌面上并重新操作…… && timeout /t 5 >nul && goto :eof
REM 关闭simproxy相关进程
SET Process=simproxy.exe
CALL :KillProcess
SET Process=v2ray.exe
CALL :KillProcess
SET Process=v2ctl.exe
CALL :KillProcess
SET Process=xray.exe
CALL :KillProcess
echo.
timeout /t 2 >nul
xcopy "C:\software\simproxy\config" "C:\Software\config\" /e /r /y >nul 2>nul
xcopy "C:\software\simproxy\firefox" "C:\Software\firefox\" /e /r /y >nul 2>nul
xcopy "C:\software\simproxy\proxy" "C:\Software\proxy\" /e /r /y >nul 2>nul
RD /s /q "C:\Software\simproxy\" >nul

"C:\Program Files\7-Zip\7z.exe" x -y "simprox*.7z" -O"C:\Software\" >nul
if exist "C:\software\simproxy\config" RD /s /q "C:\software\simproxy\config" >nul
if exist "C:\software\simproxy\firefox" rd /s /q "C:\software\simproxy\firefox" >nul
if exist "C:\software\simproxy\proxy" rd /s /q "C:\software\simproxy\proxy" >nul

move "C:\Software\config" "C:\software\simproxy\"  >nul 2>nul
move "C:\Software\firefox" "C:\software\simproxy\"  >nul 2>nul
move "C:\Software\proxy" "C:\software\simproxy\"  >nul 2>nul

echo.
DEL /q simprox*.7z
ECHO simproxy已更新完成……5秒后自动退出
ECHO.
timeout /t 5
exit /b


:KillProcess
REM --------------------关闭进程 开始--------------------
:CheckProcess
tasklist | find /i "%Process%" >nul && goto NoQuitProcess & goto KillProcessOver
:NoQuitProcess
echo.
echo 请关闭所有正在运行的FQ软件再更新，请按任意键继续
pause >nul
echo.
exit
:KillProcessOver
REM --------------------关闭进程 结束--------------------
goto :eof