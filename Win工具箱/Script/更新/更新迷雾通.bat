@echo off
title 迷雾通软件更新批处理
MODE con: COLS=50 lines=20
color 0a
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\geph-windows*.exe" "%userprofile%\Desktop\" /r /y >nul 2>nul

pushd %userprofile%\Desktop

xcopy "geph-windows*.exe" "%~dp0" /c /f /r /y >nul 2>nul
del /f /q geph-windows*.exe >nul 2>nul

:: 检测管理员权限
set file=%temp%\adm.vbs
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
	(echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "", "", "runas", 1)>%file%
	start "" /WAIT %file%
	del %file% >nul 2>&1
	exit /b
)

pushd %~dp0
if not exist "geph-windows*.exe" echo. & echo  未检测到迷雾通软件,请先将迷雾通安装包复制到桌面上再更新 & echo. &pause &exit

set geph_install=
for /f "tokens=*" %%i in ('dir /b geph-windows*.exe') do set "geph_install=%%i"

cls
::安装迷雾通软件
echo.
echo 正在更新迷雾通软件，请稍候
echo.
%~dp0%geph_install% /sp- /silent /dir=C:\software\迷雾通
del /f /q geph-windows*.exe >nul

IF EXIST "C:\software\simproxy\simproxy.exe" (
    if not exist "C:\software\simproxy\proxy\geph" md "C:\software\simproxy\proxy\geph" >nul
    del /q "C:\software\simproxy\proxy\geph\*.*" >nul
    xcopy "C:\software\迷雾通\*.*" "C:\software\simproxy\proxy\geph" /e /c /f /r /y >nul
    ECHO SimProxy中的迷雾通已更新……
) ELSE (
    ECHO 没有安装SimProxy,3秒后自动退出
    timeout /t 3
)

echo.
echo 软件正在添加防火墙
timeout /t 3
call :Allowgephgui

echo.
echo 迷雾通已自动添加防火墙出站并创建快捷方式
echo.
echo 10秒后自动退出
ECHO.
timeout /t 10
exit /b


:KillProcess
REM --------------------关闭进程 开始--------------------
ECHO.
:CheckProcess
tasklist | find /i "%Process%" >nul && goto NoQuitProcess & goto KillProcessOver
:NoQuitProcess
taskkill /f /t /im "%Process%" >nul & GOTO CheckProcess
:KillProcessOver
ECHO.
REM --------------------关闭进程 结束--------------------
goto :eof


:: #========== 防火墙放行 迷雾通 ==========#
:Allowgephgui

:: 检查当前是否放行gephgui
netsh advfirewall firewall show rule name="C:\software\迷雾通\gephgui-wry.exe" >nul 2>nul || (
	reg query "HKU\S-1-5-19\Environment" >nul 2>nul || (
		Mshta VBScript:CreateObject^("Shell.Application"^).Shellexecute^("%~f0","goto :Allowgephgui","","runas",1^)^(Window.Close^) & goto :eof
	)
	netsh advfirewall firewall add rule name="C:\software\迷雾通\gephgui-wry.exe" program="C:\software\迷雾通\gephgui-wry.exe" profile=public dir=out action=allow enable=yes >nul
	netsh advfirewall firewall add rule name="C:\software\迷雾通\geph4-client.exe" program="C:\software\迷雾通\geph4-client.exe" profile=public dir=out action=allow enable=yes >nul

	call :IPsec
	taskkill /f /im qv2ray.exe /im v2rayN.exe /im v2ray.exe /im xray.exe /im simproxy.exe /im aria2c.exe /im tor.exe /im fg.exe /im u.exe /im fg797r.exe /im u2132.exe /im ray.exe /im psiphon3.exe /im psiphon-tunnel-core.exe >nul 2>nul
	exit
)
goto :eof
:: #=====迷雾通 ===== 放行结束 ==========#


:: #========== 端口放行 ==========#
:IPsec

::开放IP策略
netsh ipsec static add rule name=SP阻止危险端口 Policy=SP策略 filterlist=SP阻止危险端口 filteraction=阻止 activate=yes >nul


goto :eof

:: #========== 放行结束 ==========#
:eof




