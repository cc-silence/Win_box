:版本:02
@ECHO OFF
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\mpam-f*.exe" "%userprofile%\Desktop\" /r /y >nul 2>nul
title %~n0 & color 0a
MODE con: COLS=60 lines=28
CD %userprofile%\Desktop
ECHO.
if %PROCESSOR_ARCHITECTURE% == AMD64 (
if exist "mpam-fex64.exe" ren mpam-fex64.exe mpam-fe64.exe >nul 2>nul
    IF NOT EXIST "mpam-fe64.exe" ECHO 系统为64位系统，桌面上没有64位安装包或没有可更新的病毒库安装包，&ECHO.&ECHO 请把“mpam-fe64.exe”复制到桌面上并重新操作…… &timeout /t 10 &exit
    SET SubjectProgram=mpam-fe64.exe
call "%~dp0Share\SigCheck.bat"
    echo.
    echo 正在更新病毒库……
    mpam-fe64.exe >nul
    DEL /q mpam-fe64.exe
) ELSE (
if exist "mpam-fe.exe" ren mpam-fe.exe mpam-fe32.exe >nul 2>nul
    IF NOT EXIST "mpam-fe32.exe" ECHO 系统为32位系统，桌面上没有32位安装包或没有可更新的病毒库安装包，&ECHO.&ECHO 请把“mpam-fe32.exe”复制到桌面上并重新操作…… &timeout /t 10 &exit
    SET SubjectProgram=mpam-fe32.exe
call "%~dp0Share\SigCheck.bat"
    echo.
    echo 正在更新病毒库……
    mpam-fe32.exe >nul
    DEL /q mpam-fe32.exe
)
ECHO 病毒库已更新……
ECHO.
timeout /t 5
exit /b

REM echo 已关闭 Windows Defender
REM reg add "HKEY_LOCAL_MACHINE\SOFTWARE\Policies\Microsoft\Windows Defender" /v "DisableAntiSpyware" /d 1 /t REG_DWORD /f >nul
REM gpupdate
REM echo 已开启 Windows Defender
REM reg add "HKEY_LOCAL_MACHINE\SOFTWARE\Policies\Microsoft\Windows Defender" /v "DisableAntiSpyware" /d 0 /t REG_DWORD /f >nul
REM gpupdate
