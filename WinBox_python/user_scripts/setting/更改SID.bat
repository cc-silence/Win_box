@echo off
chcp 936 >nul 2>&1

:版本:01
@echo off
REM title 更改系统SID
set pth=%~dp0
pushd %pth%

::清理旧sid文件
set str="%USERPROFILE%\AppData\Roaming\Microsoft\Protect"
for /f "tokens=* delims=" %%i in ('dir /ad /s /b "%str%"^|sort /r') do (
rd "%%i" /s /q) >nul 2>nul

:: 添加检测管理员权限变量并检测
set file=%temp%\adm.%RANDOM%.vbs
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
	(echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "", "", "runas", 1)>%file%
	start "" /WAIT %file%
	del %file% >nul 2>&1
	exit /b
)

if exist C:\dt.txt goto :check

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
for /f "tokens=* delims=" %%i in ('dir /ad /s /b "%str%"^|sort /r') do (
rd "%%i" /s /q) >nul 2>nul
:: 还原到当前日期
for /f %%d in ('type C:\dt.txt') do date %%d >nul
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

:: 提示
echo MSgBox "  修改完成，点【确定】，结束本次修改！稍后请手动清理垃圾!", vbOKOnly+vbInformation, "修改结果" >%temp%\info.vbs
start "" /wait "%temp%\info.vbs"
del /f %temp%\info.vbs >nul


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

