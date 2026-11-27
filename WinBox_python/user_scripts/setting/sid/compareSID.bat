@echo off
chcp 936 >nul 2>&1
:版本:01
@echo off &color 0A &title %~n0
pushd %~dp0

:: 添加检测管理员权限变量并检测
set file=%temp%\adm.%RANDOM%.vbs
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
	(echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "", "", "runas", 1)>%file%
	start "" /WAIT %file%
	del %file% >nul 2>&1
	exit /b
)

:: 还原到当前日期
for /f %%d in ('type C:\dt.txt') do date %%d >nul
:: 查看sid
for /F "tokens=1* delims=：" %%i in ('type C:\showSid.txt') do (
	if /i "%%i"=="修改前SID" set "sid_before=%%i：%%j" & set sid0=%%j
)

for /F "tokens=6-9 delims=-_" %%a in ('reg query HKU') do if not "%%d"=="" set SID=S-1-5-21-%%a-%%b-%%c-%%d
set "sid_after=修改后SID：%SID%"
set "sidProtectExit=1"
if defined sid0 if defined SID if /i not "%sid0%"=="%SID%" call :ProtectChoice

::查看密码
for /F "tokens=1" %%e in ('type C:\user.txt') do (
	set user=%%e
)
for /F "tokens=1" %%m in ('type C:\admin.txt') do (
	set admin=%%m
)

cls
echo.
echo --------------------------------------------------------------
echo.
if /i "%user%"=="WINBOX_PASSWORD_UNCHANGED" (echo 标准账户密码未修改，请使用原密码) else (echo 当前标准账户密码为：%user%，请牢记)
echo.
if /i "%admin%"=="WINBOX_PASSWORD_UNCHANGED" (echo 管理员账户密码未修改，请使用原密码) else (echo 当前管理员账户密码为：%admin%，请牢记)
echo.
echo %sid_before%
echo %sid_after%
if "%sidProtectExit%"=="0" echo 已根据 SID 对比和用户选择处理 Protect。
if "%sidProtectExit%"=="2" echo 已核实 SID 修改成功，Protect 已保留。
if "%sidProtectExit%"=="1" echo 无法确认 SID 修改成功或清理失败，未经核实不会清理 Protect。
if %sid0%==%SID% echo. &echo sid修改前后相同，sid没有修改成功，稍候请手动再修改一次 &pause
echo.
if exist "C:\MACInfo.txt" (goto check 
) else (
echo MAC地址未修改！请插上USB网卡重新修改！
pause
goto next)
:check
for /F "tokens=* delims=" %%i in ('type C:\MACInfo.txt') do echo %%i
:next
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
if exist C:\MACInfo.txt del /f /q C:\MACInfo.txt >nul 2>nul
if exist C:\user.txt del /f /q C:\user.txt >nul 2>nul
if exist C:\admin.txt del /f /q C:\admin.txt >nul 2>nul
if exist C:\Adapter.txt del /f /q C:\Adapter.txt >nul 2>nul
exit

:ProtectChoice
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0sid_completion_guard.ps1" -Action Choose
set "sidProtectExit=%errorlevel%"
if not "%sidProtectExit%"=="0" exit /b
set "str=%USERPROFILE%\AppData\Roaming\Microsoft\Protect"
for /f "tokens=* delims=" %%i in ('dir /ad /s /b "%str%" ^| sort /r') do (
    rd "%%i" /s /q
) >nul 2>nul
exit /b
