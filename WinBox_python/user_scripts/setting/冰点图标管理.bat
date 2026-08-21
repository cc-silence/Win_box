@echo off
chcp 936 >nul 2>&1

:版本:01
@ECHO OFF
color 0A
mode con: cols=45 lines=24
title 开启或禁用冰熊图标
pushd %~dp0
:: 检测管理员权限
set file=%temp%\adm.vbs
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
	(echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "", "", "runas", 1)>%file%
	start "" /WAIT %file%
	del %file% >nul 2>&1
	exit /b
)

:Menu
cls
echo.
echo. * * * * * * * * * * * * * * * * * * * * *
echo. *                                       *
echo. *          开启或禁用冰熊图标           *
echo. *                                       *
echo. * * * * * * * * * * * * * * * * * * * * *
echo.
sc query DFServ >nul || (echo. 没有检测到冰点…… &echo.&pause &exit)
echo. - - - - - - - - - - - - - - - - - - - - - -
echo. P:请选择下面相应的操作
echo.
echo.  1. 禁用冰熊图标
echo.
echo.  2. 开启冰熊图标
echo.
echo.  3. 临时开启冰熊图标
echo.
echo.  0. 退出
echo. - - - - - - - - - - - - - - - - - - - - - -
set selectOne=
set /p selectOne=请选择并回车:
if "%selectOne%"=="1" goto DisableDF
if "%selectOne%"=="2" goto EnableDF
if "%selectOne%"=="3" goto StaUi
if /i "%selectOne%"=="0" exit
goto begin

:DisableDF
echo.
echo. 禁用冰熊图标
call :GetInsDir
pushd %insdir%_$Df
for /f "usebackq tokens=4" %%i in (`sc query DFServ ^| find /i "STATE"`) do (
	if /i "%%i" == "RUNNING" ( net stop DFServ )
)
dir /A:D /B |find /i "FrzState2k.exe" >nul && ( echo 冰熊图标已经禁用不能再次禁用 &pause&goto Menu )
dir /A:A /B |find /i "FrzState2k.exe" >nul && (
taskkill /FI "STATUS eq RUNNING" /IM FrzState2k.exe /F
ren FrzState2k.exe _FrzState2k.exe
md FrzState2k.exe
)
popd
echo.
echo. 按任意键继续
pause >nul
goto Menu

:EnableDF
echo.
echo. 开启冰熊图标
call :GetInsDir
pushd %insdir%_$Df
dir /A:D /B |find /i "FrzState2k.exe" >nul && ( rd /s /q FrzState2k.exe )
taskkill /FI "STATUS eq RUNNING" /IM _FrzState2k.exe /F
dir /A:A /B |find /i "_FrzState2k.exe" >nul && ( ren _FrzState2k.exe FrzState2k.exe )
call :StSrv
timeout /T 5 >nul
tasklist /Fi "IMAGENAME eq FrzState2k.exe" /NH |find /i "FrzState2k.exe" >nul || ( start "" FrzState2k.exe )
popd
echo.
echo. 按任意键继续
pause >nul
goto Menu

:StaUi
call :StSrv
call :GetInsDir
pushd %insdir%_$Df
dir /A:D /B |find /i "FrzState2k.exe" >nul || ( net stop DFServ & net start DFServ )
dir /A:A /B |find /i "_FrzState2k.exe" >nul && ( start "" _FrzState2k.exe )
popd
echo.
echo. 操作完毕 - 按任意键继续
pause >nul
goto Menu

:GetInsDir
:: 获取程序路径
for /f "usebackq tokens=2,*" %%i in (`reg query "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\services\DFServ" /v ImagePath 2^>nul ^| find /i "ImagePath"`) do (
	if not "%%j" == "" ( call :Getph insdir "%%j" )
)
exit /b

:StSrv
:: 启动冰点服务
for /f "usebackq tokens=4" %%i in (`sc qc DFServ ^| find /i "START_TYPE"`) do (
	if /i not "%%i" == "AUTO_START" ( sc config DFServ start= auto )
)
for /f "usebackq tokens=4" %%i in (`sc query DFServ ^| find /i "STATE"`) do (
	if /i not "%%i" == "RUNNING" ( net start DFServ )
)
exit /b

:Getph
set %1=%~d2%~p2
exit /b
