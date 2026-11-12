@echo off
chcp 936 >nul 2>&1
:版本:01
@echo off
setlocal EnableExtensions DisableDelayedExpansion
if /i "%~1"=="--self-test" goto :SelfTest
REM title 更改系统SID
set pth=%~dp0
pushd "%pth%"

:: 添加检测管理员权限变量并检测
set file=%temp%\adm.%RANDOM%.vbs
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
	(echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "%~1", "", "runas", 1)>%file%
	start "" /WAIT %file%
	del %file% >nul 2>&1
	exit /b
)

if /i "%~1"=="--resume" goto :check

if not exist "%~dp0sid_completion_guard.ps1" (
    echo 缺少配套文件 sid_completion_guard.ps1，本次尚未修改 SID。
    pause
    exit /b 1
)
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0sid_notice.ps1"
if errorlevel 1 exit /b 1
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0sid_completion_guard.ps1" -Action Capture
if errorlevel 1 (
    echo 无法保存本次 SID 核验记录，本次尚未修改 SID，Protect 未清理。
    pause
    exit /b 1
)

::查询原始SID
color 1a
for /f "tokens=6-9 delims=-_" %%a in ('reg query HKU') do if not "%%d"=="" set SID=S-1-5-21-%%a-%%b-%%c-%%d
ECHO 修改前SID：%SID% >C:\showSid.txt
::保存当前系统日期
for /f "tokens=1-3 delims=/ " %%d in ('date /T') do echo %%d/%%e/%%f >C:\dt.txt
::修改系统时间
for /f "tokens=1-2 delims=/ " %%i in ('date /T') do set "setDate=%%i/%%j"
if not "%setDate%"=="2019/04" date 2019/04/03
::设置下个阶段开机启动
reg add HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v next /t REG_SZ /d "\"%~f0\" --resume" /f >nul 2>nul
if errorlevel 1 goto :ToolFailed
::调用sid修改工具开始修改
if %PROCESSOR_ARCHITECTURE% == AMD64 (
"%~dp0sidchg64-2.0p.exe" /KEY:34D6g-4gTZk-voWtk-LZ /F /R
) else (
"%~dp0sidchg-2.0p.exe" /KEY:34D6g-4gTZk-voWtk-LZ /F /R
)

set "sidToolExit=%errorlevel%"
if not "%sidToolExit%"=="0" goto :ToolFailed
exit /b 0

:check
color 0a
:: 还原到当前日期
call :RestoreDate
if errorlevel 1 (
    echo 日期恢复失败，已保留恢复记录，Protect 未清理。
    pause
    exit /b 1
)
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0sid_completion_guard.ps1" -Action Complete
set "sidVerifyExit=%errorlevel%"
:: 查看sid
for /F "tokens=1* delims=：" %%i in ('type C:\showSid.txt') do (
	if /i "%%i"=="修改前SID" set "sid_before=%%i：%%j" & set sid0=%%j
)

for /F "tokens=6-9 delims=-_" %%a in ('reg query HKU') do if not "%%d"=="" set SID=S-1-5-21-%%a-%%b-%%c-%%d
set "sid_after=修改后SID：%SID%"

echo.
echo --------------------------------------------------------------
echo.
echo %sid_before%
echo %sid_after%
echo.
if "%sidVerifyExit%"=="0" (
    echo 已核实机器 SID 变更且完成重启，原用户的旧 Protect 目录已处理。
) else if "%sidVerifyExit%"=="2" (
    echo 已核实机器 SID 变更；已按选择保留 Protect。
) else (
    echo SID 修改未成功或无法确认，未通过核验时不会清理 Protect。
    echo 请查看上方核验提示，不要把这次操作当成修改成功。
)
echo.
pause

:: 在注册表中取消自动登陆
reg add "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" /v AutoAdminLogon /d 0 /f >nul 2>nul
reg delete "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" /v DefaultUserName /f >nul 2>nul
reg delete "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" /v DefaultPassword /f >nul 2>nul
reg add HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System /v EnableLUA /t REG_DWORD /d 0x1 /f >nul 2>nul
reg delete HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v next /f >nul 2>nul

:: 清理不需要的文件
cd /d %userprofile%
if exist C:\showSid.txt del /f /q C:\showSid.txt >nul 2>nul
if exist C:\dt.txt del /f /q C:\dt.txt >nul 2>nul
if "%sidVerifyExit%"=="2" exit /b 0
exit /b %sidVerifyExit%

:ToolFailed
echo SID 工具或登录后处理设置失败，正在尝试恢复日期并清理临时记录。
call :RestoreDate
if errorlevel 1 (
    echo 日期恢复失败，已保留恢复记录，Protect 未清理。
    pause
    exit /b 1
)
reg delete HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v next /f >nul 2>nul
if exist C:\showSid.txt del /f /q C:\showSid.txt >nul 2>nul
if exist C:\dt.txt del /f /q C:\dt.txt >nul 2>nul
echo 本次未清理 Protect。
pause
exit /b 1

:SelfTest
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0sid_completion_guard.ps1" -SelfTest
exit /b %errorlevel%

:RestoreDate
set "dateRestoreExit=1"
if not exist C:\dt.txt exit /b 1
for /f %%d in ('type C:\dt.txt') do (
    date %%d >nul
    if not errorlevel 1 set "dateRestoreExit=0"
)
exit /b %dateRestoreExit%
