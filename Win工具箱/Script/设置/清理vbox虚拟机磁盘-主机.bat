:版本:02
@echo off
SetLocal EnableDelayedExpansion
color 0a & title %~n0
ECHO.
ECHO        清理vbox虚拟机磁盘-主机
ECHO.
for /f "usebackq tokens=2,* delims= " %%i in (`reg query "HKLM\SOFTWARE\Oracle\VirtualBox" /v InstallDir 2^>nul ^|find /i "InstallDir"`) do (
	if not "%%~fj" == "" set vboxp=%%~fj
)
if not exist "%vboxp%\VBoxManage.exe" (
    echo.
    echo    未检测到 VirtualBox，本脚本只支持压缩 Vbox 虚拟机磁盘。
    echo    请先安装 VirtualBox 后再运行。
    echo.
    pause
    exit /b 1
)
set path=%path%;%vboxp%

echo.
echo    是否已在虚拟机内部运行过清理vbox虚拟机磁盘-虚拟机？
echo    没运行过直接压缩基本没效果。
choice /c YN /t 10 /d Y /m "已运行过按 Y 继续，没运行请按 N 退出，10秒后默认继续"
if errorlevel 2 exit /b 0

:begin
echo.
echo.
echo    如果不进行虚拟机磁盘压缩，请直接关闭此窗口即可。
echo    管理员窗口不支持拖拽，请右键粘贴 vdi 文件完整路径后按回车：
echo.
set life_r=
set /p life_r=   路径:
call :StripQuotes life_r
if not defined life_r (
    echo.
    echo    路径为空，请重新输入。
    goto begin
)
if /i "%life_r:~-5%"==".vmdk" (
    echo.
    echo    VirtualBox 不支持直接压缩 vmdk 文件。
    echo    请在 VirtualBox 中先把磁盘转成 vdi 后再用本脚本压缩。
    goto begin
)
if /i not "%life_r:~-4%"==".vdi" (
    echo.
    echo    只支持 vdi 文件，请重新输入。
    goto begin
)
if not exist "%life_r%" (
    echo.
    echo    文件不存在，请检查路径后重新输入。
    echo    %life_r%
    goto begin
)
for %%D in ("%life_r%") do set "diskdir=%%~dpD"
dir /b /a-d "%diskdir%Snapshots\*" >nul 2>nul && (
    echo.
    echo    检测到快照目录有快照文件，压缩前请先删除全部快照。
    echo    有快照时压缩会被拒绝。
    pause
    goto begin
)
echo.
echo    正在压缩：
echo    %life_r%
echo.
"%vboxp%\VBoxManage.exe" modifymedium disk "%life_r%" --compact
if errorlevel 1 (
    echo.
    echo    压缩失败，请确认虚拟机已关机且磁盘未被占用。
    pause
    exit /b 1
)
echo.
echo    压缩完成。
pause >nul
cls
goto begin

:StripQuotes
if not defined %~1 goto :eof
setlocal EnableDelayedExpansion
set "_v=!%~1!"
set "_v=%_v:"=%"
:StripLeadSpace
if "!_v:~0,1!"==" " set "_v=!_v:~1!" & goto StripLeadSpace
endlocal & set "%~1=%_v%"
goto :eof
