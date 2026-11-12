@echo off
if /i "%~1"=="--self-test" goto :SidNoticeSelfTest
chcp 936 >nul 2>&1
:版本:01
@echo off
color 1a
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
    echo 缺少 SID 核验文件，不能开始修改 SID。
    pause
    exit /b 1
)
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0sid_completion_guard.ps1" -Action Capture -Context Move
if errorlevel 1 (
    echo 无法记录当前账户信息，本次尚未开始修改 SID，Protect 未清理。
    pause
    exit /b 1
)

::查询原始SID
for /f "tokens=6-9 delims=-_" %%a in ('reg query HKU') do if not "%%d"=="" set SID=S-1-5-21-%%a-%%b-%%c-%%d
ECHO 修改前SID：%SID% >C:\showSid.txt
::保存当前系统日期
for /f "tokens=1-3 delims=/ " %%d in ('date /T') do echo %%d/%%e/%%f >C:\dt.txt
::修改系统时间
for /f "tokens=1-2 delims=/ " %%i in ('date /T') do set "setDate=%%i/%%j"
if not "%setDate%"=="2019/04" date 2019/04/03
::设置下个阶段开机启动
reg add HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v next /t REG_SZ /d "%~dp0compareSID.bat" /f >nul 2>nul
::调用sid修改工具开始修改
if %PROCESSOR_ARCHITECTURE% == AMD64 (
"%~dp0sidchg64-2.0p.exe" /KEY:34D6g-4gTZk-voWtk-LZ /F /R
) else (
"%~dp0sidchg-2.0p.exe" /KEY:34D6g-4gTZk-voWtk-LZ /F /R
)

exit /b



:SidNoticeSelfTest
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0sid_notice.ps1" -SelfTest
exit /b %errorlevel%
