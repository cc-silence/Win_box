@echo off
echo.
echo 正在验证数字签名……
reg ADD HKCU\SOFTWARE\Sysinternals\sigcheck /v EulaAccepted /t REG_DWORD /d 0x1 /f >nul 2>nul
if %PROCESSOR_ARCHITECTURE% == AMD64 (
SET "sigcheck=%~dp0sigcheck64.exe"
) else (
SET "sigcheck=%~dp0sigcheck.exe"
)
for /f "tokens=2 delims=:" %%a in ('%sigcheck% "%SubjectProgram%" ^| FINDSTR /i "Verified"') do set Verified=%%a
REM 如果数字签名未通过，提示重新复制安装包
IF /i NOT %Verified%==Signed (ECHO 该软件未通过数字签名，说明安装包有问题，请重新复制安装包并重新操作…… & del %SubjectProgram% &timeout /t 5 &exit)
echo.
echo 数字签名正常
exit /b