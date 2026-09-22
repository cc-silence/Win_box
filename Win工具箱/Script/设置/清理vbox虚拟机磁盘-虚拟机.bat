:版本:02
@ECHO OFF
setlocal EnableDelayedExpansion
color 0a & title %~n0
ECHO.
ECHO        清理vbox虚拟机磁盘-虚拟机
ECHO.
set "SDEL=%~dp0sdelete.exe"
if /i "%PROCESSOR_ARCHITEW6432%"=="AMD64" set "SDEL=%~dp0sdelete64.exe"
if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" set "SDEL=%~dp0sdelete64.exe"
if not exist "%SDEL%" (
    ECHO.
    ECHO        未找到 sdelete 程序，无法清零空闲空间。
    ECHO        脚本目录需要随附 sdelete.exe / sdelete64.exe。
    ECHO.
    pause
    exit /b 1
)
reg ADD HKCU\SOFTWARE\Sysinternals\SDelete /v EulaAccepted /t REG_DWORD /d 0x1 /f >nul 2>nul
FOR %%i IN (D: E: F: G: H: I: J: K: L: M: N: O: P: Q: R: S: T: U: V: W: X: Y: Z:) DO (net use %%i /d) >nul 2>nul
For %%I In (C: D: E: F: G: H: I: J: K: L: M: N: O: P: Q: R: S: T: U: V: W: X: Y: Z:) Do "%SDEL%" -z %%I
ECHO.
ECHO        清零完成！还没结束——
ECHO        请回到主机运行“清理vbox虚拟机磁盘-主机”做压缩，磁盘才会真正变小。
ECHO        必须在虚拟机关机状态下做，本虚拟机10秒后自动关机。
timeout /t 10 >nul
shutdown -s -t 00
