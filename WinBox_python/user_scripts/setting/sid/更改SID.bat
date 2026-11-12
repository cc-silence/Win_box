@echo off
chcp 936 >nul 2>&1
:版本:01
@echo off
if /i "%~1"=="--self-test" goto :SidNoticeSelfTest
REM title 更改系统SID
set pth=%~dp0
pushd %pth%

:: 添加检测管理员权限变量并检测
set file=%temp%\adm.%RANDOM%.vbs
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
	(echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "", "", "runas", 1)>%file%
	start "" /WAIT %file%
	del %file% >nul 2>&1
	exit /b
)

if exist C:\dt.txt goto :check

if not exist "%~dp0sid_notice.ps1" (
    echo 缺少提醒配套文件 sid_notice.ps1，本次尚未开始修改 SID。
    pause
    exit /b 1
)
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0sid_notice.ps1"
if errorlevel 1 (
    echo 提醒或倒计时未正常完成，本次尚未开始修改 SID。
    pause
    exit /b 1
)

if not exist "%~dp0sid_completion_guard.ps1" (
    echo 缺少 SID 核验配套文件，本次尚未修改 SID，Protect 未清理。
    pause
    exit /b 1
)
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
reg add HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v next /t REG_SZ /d "%~dp0更改SID.bat" /f >nul 2>nul
::调用sid修改工具开始修改
if %PROCESSOR_ARCHITECTURE% == AMD64 (
"%~dp0sidchg64-2.0p.exe" /KEY:34D6g-4gTZk-voWtk-LZ /F /R
) else (
"%~dp0sidchg-2.0p.exe" /KEY:34D6g-4gTZk-voWtk-LZ /F /R
)

exit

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

cls
echo.
echo --------------------------------------------------------------
echo.
echo %sid_before%
echo %sid_after%
echo.
if %sid0%==%SID% echo. &echo sid修改前后相同，sid没有修改成功，稍候请手动再修改一次 &pause
echo.
echo.
echo --------------------------------------------------------------

if not "%sidVerifyExit%"=="0" if not "%sidVerifyExit%"=="2" (
    echo SID 修改未成功或无法确认，Protect 未经核实不会清理。
    pause
    goto :SkipCompletionMessage
)
if "%sidVerifyExit%"=="0" echo 已核实机器 SID 变更并完成重启，原用户旧 Protect 目录已处理。
if "%sidVerifyExit%"=="2" echo 已按选择保留 Protect。

:: 提示
echo MSgBox "  修改完成，点【确定】，结束本次修改！稍后请手动清理垃圾!", vbOKOnly+vbInformation, "修改结果" >%temp%\info.vbs
start "" /wait "%temp%\info.vbs"
del /f %temp%\info.vbs >nul


:SkipCompletionMessage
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
exit


:SidNoticeSelfTest
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0sid_notice.ps1" -SelfTest
exit /b %errorlevel%

:RestoreDate
set "dateRestoreExit=1"
if not exist C:\dt.txt exit /b 1
for /f %%d in ('type C:\dt.txt') do (
    date %%d >nul
    if not errorlevel 1 set "dateRestoreExit=0"
)
exit /b %dateRestoreExit%
