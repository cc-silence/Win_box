:版本:01
@ECHO OFF
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\fg*.exe" "%userprofile%\Desktop\" /r /y >nul 2>nul
CD %userprofile%\Desktop
title %~n0 & color 0a
MODE con: COLS=60 lines=28
ECHO.

IF NOT EXIST "fg*.exe" ECHO.&ECHO 未检测到自由门，请先将“fg*.exe”复制到桌面上并重新操作 &echo 10秒后自动退出…… &timeout /t 10 &exit

echo.
call :SingleSoftSig fg*.exe
echo.
echo 如果软件数字签名不正常请关闭此窗口
echo.
pause


MODE con: COLS=60 lines=28
echo.
if exist "C:\software\temp" rd /s /q "C:\software\temp" 
md "C:\software\temp" >nul
if not exist "C:\software\zym" md "C:\software\zym" >nul
xcopy "%userprofile%\Desktop\fg*.exe" "C:\software\zym" /f /r /y >nul
xcopy "%userprofile%\Desktop\fg*.exe" "C:\software\temp" /f /r /y >nul
for /f "tokens=* delims=" %%i in ('dir /a /b "C:\software\temp"') do (
    set filename=%%i
)

rd /s /q "C:\software\temp"


:update
IF EXIST "C:\software\simproxy\simproxy.exe" (
    SET Process=fg.exe
    CALL :KillProcess
    ren "%userprofile%\Desktop\%filename%" fg.exe
    if not exist "C:\software\simproxy\proxy\fg" md ""C:\software\simproxy\proxy\fg"
    xcopy "%userprofile%\Desktop\fg.exe" "C:\software\simproxy\proxy\fg" /f /r /y >nul
    ECHO SimProxy中的自由门已更新……
) ELSE (
    ECHO 没有安装SimProxy,3秒后自动退出
    timeout /t 3
)

DEL /f /q "%userprofile%\Desktop\fg*.exe" >nul

echo.
echo 正在桌面创建快捷方式
call :kuaijiefangshi

echo.
echo 软件正在添加防火墙
timeout /t 3
call :allowzym

echo.
echo 自由门已自动添加防火墙出站并创建快捷方式
echo.
echo 请自行设置自由门代理，10秒后自动退出
ECHO.
timeout /t 10
del %~dp0addrule.bat >nul
del %userprofile%\Desktop\fg*.exe >nul
exit /b


:KillProcess
REM --------------------关闭进程 开始--------------------
ECHO.
:CheckProcess
tasklist | find /i "%Process%" >nul && goto NoQuitProcess & goto KillProcessOver
:NoQuitProcess
echo 请关闭所有正在打开的FQ软件再更新，请按任意键继续
pause >nul
exit
:KillProcessOver
ECHO.
REM --------------------关闭进程 结束--------------------
goto :eof

:: #========== 检查单个软件数字签名 ==========#
:SingleSoftSig

PowerShell -Command "& { $host.UI.RawUI.BufferSize = new-object System.Management.Automation.Host.Size(100,40);$item = dir '%~1';Write-Host "`n正在检查 $($item.Name) 的数字签名...";$sig=Get-AuthenticodeSignature $item.FullName;if ( $sig.Status -eq 'Valid' ){Write-Host "`n此数字签名正常" -ForegroundColor Green;exit 0} else {Write-Host "`n此数字签名异常" -ForegroundColor Red;exit 1}}"

goto :eof
:: #=====  数字签名 ===== 检查结束 ==========#

:: #========== 防火墙放行自由门==========#
:allowzym
pushd %~dp0
(
echo :addrule
echo @echo off
echo pushd %%~dp0
echo color 0a ^& MODE con: COLS=60 lines=28
echo netsh advfirewall firewall show rule name="C:\software\zym\%filename%" ^>nul 2^>nul ^|^| ^( 
echo 	reg query "HKU\S-1-5-19\Environment" ^>nul 2^>nul ^|^| ^(
echo 		Mshta VBScript:CreateObject^^("Shell.Application"^^^).Shellexecute^^^("%~dp0addrule.bat","goto :allowzym","","runas",1^^^)^^(Window.Close^^^) ^& goto :eof
echo 	^)
echo 	netsh advfirewall firewall add rule name="C:\software\zym\%filename%" program="C:\software\zym\%filename%" profile=public dir=out action=allow enable=yes
echo 	exit
echo ^)
echo exit /b
) >%~dp0addrule.bat

call %~dp0addrule.bat

goto :eof

:: #===== 自由门===== 放行结束 ==========#

:kuaijiefangshi
set Program=C:\software\zym\%filename%

::设置快捷方式名称（必选）
set LnkName=%filename%

::设置程序的工作路径，一般为程序主目录，此项若留空，脚本将自行分析路径
set WorkDir=

::设置快捷方式显示的说明（可选）
::set Desc=这是我的个人程序。

if not defined WorkDir call:GetWorkDir "%Program%"
(echo Set WshShell=CreateObject("WScript.Shell"^)
echo strDesKtop=WshShell.SpecialFolders("DesKtop"^)
echo Set oShellLink=WshShell.CreateShortcut(strDesKtop^&"\%LnkName%.lnk"^)
echo oShellLink.TargetPath="%Program%"
echo oShellLink.WorkingDirectory="%WorkDir%"
echo oShellLink.WindowStyle=1
echo oShellLink.Description="%Desc%"
echo oShellLink.Save)>makelnk.vbs
echo.
echo 桌面快捷方式创建成功！
makelnk.vbs
ping -n 2 127.0.0.1 >nul
del /f /q makelnk.vbs
goto :eof
:GetWorkDir
set WorkDir=%~dp1
set WorkDir=%WorkDir:~,-1%
goto :eof

:eof