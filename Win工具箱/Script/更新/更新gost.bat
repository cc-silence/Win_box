:版本:01
@ECHO OFF
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\gost*.zip" "%userprofile%\Desktop\" /r /y >nul 2>nul
CD %userprofile%\Desktop
title %~n0 & color 0a
MODE con: COLS=60 lines=28
ECHO.
if not exist gost*.zip echo 没有检测到gost内核，请先将gost内核复制到桌面上，按任意键退出  &pause >nul &exit

if exist "C:\software\gost" (
    SET Process=gost.exe
    CALL :KillProcess
    "C:\Program Files\7-Zip\7z.exe" x -y "gost*.zip" -O"C:\software\gost" >NUL
)

IF EXIST "C:\software\simproxy" (
    SET Process=gost.exe
    CALL :KillProcess
    "C:\Program Files\7-Zip\7z.exe" x -y "gost*.zip" -O"C:\software\simproxy\proxy\gost\" >NUL
    ECHO SimProxy中的gost内核已更新……
) ELSE (
    ECHO 没有安装SimProxy
)

DEL /q gost*.zip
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