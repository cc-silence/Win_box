:版本:02
@ECHO OFF
title %~n0 & color 0a
MODE con: COLS=60 lines=28
IF NOT EXIST %USERPROFILE%\AppData\Local\Temp MD %USERPROFILE%\AppData\Local\Temp
REM --------------------检测管理员权限 开始--------------------
set file=%temp%\adm.%RANDOM%.vbs
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
  (echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "s1", "", "runas", 1)>%file%
  start "" /WAIT %file%
  del %file%>nul 2>&1
  goto :eof
)
REM --------------------检测管理员权限 结束--------------------
reg ADD HKCU\SOFTWARE\Sysinternals\sigcheck /v EulaAccepted /t REG_DWORD /d 0x1 /f >nul 2>nul
REM SID
for /f "tokens=6-8 delims=-_" %%a in ('reg query HKU') do if not "%%d"=="" set SID=S-1-5-21-%%a-%%b-%%c
REM 获取标准帐户名称
for /f "tokens=3 delims=\" %%f in ('reg query "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\%SID%-1001" /v "ProfileImagePath" 2^>nul ^|findstr ProfileImagePath 2^>nul') do set usr=%%f
ECHO.
CD C:\Users\%usr%\Desktop
ECHO.
ECHO 更新Vbox前一定要先关闭Vbox，否则会把虚拟机更新坏……
ECHO.
tasklist | find /i "VirtualBox.exe" >nul && ECHO "Vbox虚拟机未关闭，请关闭后再重新操作……" && timeout /t 5 && exit
IF NOT EXIST VirtualBox*.exe ECHO Vbox更新包不存在，请把安装包复制到桌面上后再重新操作……&timeout /t 5 &exit
IF NOT EXIST Oracle_VirtualBox_Extension_Pack*.vbox-extpack (
	IF NOT EXIST Oracle_VM_VirtualBox_Extension_Pack*.vbox-extpack (
	ECHO Vbox扩展包不存在，请把扩展包复制到桌面上后重新操作……&timeout /t 5 &exit
	)
)
REN VirtualBox*.exe VirtualBox.exe >nul
echo.
echo 正在验证数字签名……
if %PROCESSOR_ARCHITECTURE% == AMD64 (
  SET sigcheck=%~dp0Share\sigcheck64.exe
) else (
  SET sigcheck=%~dp0Share\sigcheck.exe
)
SET SubjectProgram=VirtualBox.exe
for /f "tokens=2 delims=:" %%a in ('%sigcheck% "%SubjectProgram%" ^| FINDSTR /i "Verified"') do set Verified=%%a
REM 如果数字签名未通过，提示重新复制安装包
IF /i NOT %Verified%==Signed (ECHO %SubjectProgram%未通过数字签名，说明安装包有问题，请重新复制安装包并重新操作…… &timeout /t 5 &exit)
echo.
echo 数字签名正常
echo.
if exist Oracle_VirtualBox_Extension_Pack*.vbox-extpack (
ren Oracle_VirtualBox_Extension_Pack*.vbox-extpack Oracle_VirtualBox_Extension_Pack.vbox-extpack
set vbox-extpack=Oracle_VirtualBox_Extension_Pack.vbox-extpack
if exist "C:\Program Files\Oracle\VirtualBox\ExtensionPacks\Oracle_VirtualBox_Extension_Pack" set vbox-extpack_name=Oracle VirtualBox Extension Pack
if exist "C:\Program Files\Oracle\VirtualBox\ExtensionPacks\Oracle_VM_VirtualBox_Extension_Pack" set vbox-extpack_name=Oracle VM VirtualBox Extension Pack
)
if exist Oracle_VM_VirtualBox_Extension_Pack*.vbox-extpack (
ren Oracle_VM_VirtualBox_Extension_Pack*.vbox-extpack Oracle_VM_VirtualBox_Extension_Pack.vbox-extpack
set vbox-extpack=Oracle_VM_VirtualBox_Extension_Pack.vbox-extpack
if exist "C:\Program Files\Oracle\VirtualBox\ExtensionPacks\Oracle_VirtualBox_Extension_Pack" set vbox-extpack_name=Oracle VirtualBox Extension Pack
if exist "C:\Program Files\Oracle\VirtualBox\ExtensionPacks\Oracle_VM_VirtualBox_Extension_Pack" set vbox-extpack_name=Oracle VM VirtualBox Extension Pack
)
echo 正在更新Vbox……
VirtualBox.exe --silent
"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe" extpack uninstall "%vbox-extpack_name%"
echo Y | "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe" extpack install "%vbox-extpack%"
"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe" hostonlyif remove "VirtualBox Host-Only Ethernet Adapter" >nul 2>nul
DEL /q *VirtualBox*
ECHO Vbox已更新完成，5秒后自动退出
ECHO.
timeout /t 5
exit




