@echo off
chcp 936 >nul 2>&1
:版本:02
color 0a & title %~n0
ECHO.
ECHO        清理虚拟机磁盘空间
ECHO.
reg ADD HKCU\SOFTWARE\Sysinternals\SDelete /v EulaAccepted /t REG_DWORD /d 0x1 /f >nul 2>nul
if %PROCESSOR_ARCHITECTURE% == AMD64 (
    FOR %%i IN (D: E: F: G: H: I: J: K: L: M: N: O: P: Q: R: S: T: U: V: W: X: Y: Z:) DO (net use %%i /d) >nul 2>nul
    For %%I In (C: D: E: F: G: H: I: J: K: L: M: N: O: P: Q: R: S: T: U: V: W: X: Y: Z:) Do "%~dp0sdelete64.exe" -z %%I
    ECHO 清理完成，10 秒后自动关机。请等待执行完成... &timeout /t 10 &shutdown -s -t 00
) ELSE (
    FOR %%i IN (D: E: F: G: H: I: J: K: L: M: N: O: P: Q: R: S: T: U: V: W: X: Y: Z:) DO (net use %%i /d) >nul 2>nul
    For %%I In (C: D: E: F: G: H: I: J: K: L: M: N: O: P: Q: R: S: T: U: V: W: X: Y: Z:) Do "%~dp0sdelete.exe" -z %%I
    ECHO 清理完成，10 秒后自动关机。请等待执行完成... &timeout /t 10 &shutdown -s -t 00
)
