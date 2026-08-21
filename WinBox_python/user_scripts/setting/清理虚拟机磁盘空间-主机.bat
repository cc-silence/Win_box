@echo off
chcp 936 >nul 2>&1

:版本:01
@echo off
color 0a & title %~n0
ECHO.
ECHO        清理虚拟机磁盘空间
ECHO.
IF NOT EXIST "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe" ECHO 没有检测到Vbox相关功能，请重新安装Vbox后再运行此功能…… &timeout /t 5 &exit

for /f "usebackq tokens=2,* delims= " %%i in (`reg query "HKLM\SOFTWARE\Oracle\VirtualBox" /v InstallDir 2^>nul ^|find /i "InstallDir"`) do (
	if not "%%~fj" == "" set vboxp=%%~fj
)
if not exist "%vboxp%\VBoxManage.exe" set vbm=none

for /f "usebackq tokens=2,* delims= " %%a in (`reg query "HKLM\SOFTWARE\Wow6432Node\VMware, Inc.\VMware Workstation" /v InstallPath 2^>nul ^|find /i "InstallPath"`) do (
	if not "%%~fb" == "" set vmp=%%~fb
)
if not exist "%vmp%\vmware-vdiskmanager.exe" set vmdsk=none

set apath=%vboxp%;%vmp%
if not "%apath%"=="" set path=%path%;%apath%

:begin
echo.
echo.
echo.   如果不进行虚拟机磁盘压缩，请直接关闭此窗口即可。
echo.
set life_r=
set /p life_r=   请将要压缩的vdi/vmdk虚拟磁盘文件拖到本窗口后按回车键:
echo %life_r% |findstr /I /R ".*\.vdi\>" >nul && goto yvdi
echo %life_r% |findstr /I /R ".*\.vmdk\>" >nul && goto yvmdk
echo.
echo 选择的格式不正确或路径有误。&pause &cls &goto begin
exit

:yvdi
if "%vbm%"=="none" (
    echo.
    echo     未发现系统安装 VirtualBox
    echo.
    echo     按任意键继续 ...
    pause>nul
) else (
	VBoxManage.exe modifyhd %life_r% --compact
	pause>nul|echo   压缩已完成，按任意键继续
)
cls
goto begin

:yvmdk
if "%vmdsk%"=="none" (
    echo.
    echo     未发现系统安装 VMware Workstation
    echo.
    echo     按任意键继续 ...
    pause>nul
) else (
	vmware-vdiskmanager.exe -k %life_r%
	pause>nul|echo   压缩已完成，按任意键继续
)
cls
goto begin
