:版本:02
@echo off
pushd %~dp0
title %~n0 & color 0a

set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\windows*.msu" "%userprofile%\Desktop" /r /y >nul 2>nul
if not exist "%~dp0windows*.msu" xcopy "%userprofile%\Desktop\windows*.msu" %~dp0 /r /y >nul 2>nul
del /q "%userprofile%\Desktop\windows*.msu" >nul 2>nul
ren %~dp0windows*.msu windows.msu >nul 2>nul

cls
echo.
dir /a-d /b "%~dp0windows*.msu" >nul 2>nul
if errorlevel 1 (
	echo. 
	echo   !未检测到微软系统补丁! 请将系统补丁放到桌面上！5秒后自动退出
	timeout /t 5 & exit
)

if exist "%SystemRoot%\SysWOW64" path %path%;%windir%\SysNative;%SystemRoot%\SysWOW64;%~dp0
bcdedit >nul
if '%errorlevel%' NEQ '0' (goto UACPrompt) else (goto UACAdmin)
:UACPrompt
%1 start "" mshta vbscript:createobject("shell.application").shellexecute("""%~0""","::",,"runas",1)(window.close)&exit
exit /B
:UACAdmin
cd /d "%~dp0"
echo 已获取管理员权限

SET SubjectProgram=windows.msu
call "%~dp0Share\SigCheck.bat"
echo.


pushd %~dp0
echo .>%windir%\1.txt
if exist %windir%\1.txt (del /f /q /a %windir%\1.txt>nul 2>nul) else (
cls&echo.&echo.&echo 请右键本程序 选择 ◆以管理员身份运行◆ &ping -n 3 127.1 >nul &exit)

SetLocal EnableDelayedExpansion EnableExtensions

ver|find /i " 5." >nul&&goto gotAdmin

bcdedit|find /i "Windows Boot Manager" > nul || goto UACPrompt

goto gotAdmin

:UACPrompt
echo Set UAC = CreateObject^("Shell.Application"^) > "%temp%\getadmin.vbs"
echo UAC.ShellExecute "%~s0", "", "", "runas", 1 >> "%temp%\getadmin.vbs"
"%temp%\getadmin.vbs"
exit /B

:gotAdmin
if exist "%temp%\getadmin.vbs" ( del /f /q "%temp%\getadmin.vbs" )
pushd "%CD%"
cd /d "%~dp0"
::--------------------------------------
set "bit=x86"
if exist "%systemroot%\Syswow64" if /i not %PROCESSOR_IDENTIFIER:~0,3%==x86 (
    set "bit=x64"
)
if "%PROCESSOR_ARCHITEW6432%"=="AMD64" (
    set "reg64= /reg:64"
    set "strpath=%SystemRoot%\sysnative"
) else (
    set "reg64="
    set "strpath=%SystemRoot%\system32"
)
cls
echo.
echo 备份当前更新服务的状态...
echo @echo off>restsrv.bat
set "dt=%date:~,10%"
set "dt=%dt:/=.%"
echo rem 备份日期%dt%>>restsrv.bat
(for /f "tokens=2" %%i in ('sc query state^= all^|findstr /i "SERVICE_NAME"^|findstr /i "wuauserv"') do (
    for /f "tokens=4,6 delims=:_ " %%j in ('sc qc %%i^|findstr /i "START_TYPE"') do (
        set str=%%j
        if not "%%k"=="" set "str=delayed-auto"
        echo;sc config %%i start= !str!
    )
))>>restsrv.bat
echo 当前更新服务的状态备份完毕
echo.
rem 停止更新服务
sc config wuauserv start=  demand>nul 2>nul
net stop wuauserv >nul 2>nul
echo.
md cab
::判断win10或win11系统
ver|findstr /i "14393 17763 19041 19042 19044">nul && set sysVer=10
ver|findstr /i "14393 17763 19041 19042 19044">nul || set sysVer=11
if %sysVer%==11 (call :win11) else (call :win10)
::安装系统补丁
DISM /online /add-package /packagepath:cab  /NoRestart
rd /q /s cab 2>nul
del %~dp0windows.msu >nul 2>nul
net stop wuauserv
ren C:\Windows\System32\drivers\etc\MntSrv.txt MntSrv.bat >nul
sc config wuauserv start=  disabled>nul 2>nul
echo.
echo 正在恢复系统原来的更新服务设置
call restsrv.bat
del restsrv.bat
echo.
echo 补丁安装完毕，稍后自动重新启动电脑
echo.
echo 程序将在15秒后关闭...
::设置下个阶段开机启动
if exist C:\software\win11.bat (reg add HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v next /t REG_SZ /d "C:\software\win11.bat" /f >nul 2>nul) &echo. &echo 稍后系统将重新启动，然后会获取管理员权限，清除win11更新补丁后添加的防火墙规则
ping -n 7 127.0>nul
echo.
start shutdown -r -t 00

Exit

:win11
pushd %~dp0
(
:firewall
echo @echo off
echo pushd %%~dp0
echo color 0a ^& MODE con: COLS=60 lines=28
echo echo.
echo reg query "HKU\S-1-5-19\Environment" ^>nul 2^>nul ^|^| ^(
echo Mshta VBScript:CreateObject^^("Shell.Application"^^^).Shellexecute^^^("C:\software\win11.bat","goto :firewall","","runas",1^^^)^^(Window.Close^^^) ^& goto :eof
echo ^)
echo echo 已获取管理员权限
echo echo.
echo echo 正在清除更新补丁后添加的防火墙规则，请耐心等待……
echo timeout /t 5 ^>nul
echo call C:\Windows\System32\drivers\etc\ClearFwRule.bat
echo reg delete HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v next /f ^>nul 2^>nul
echo echo.
echo echo 防火墙规则已清除,请再手动检查一下
echo timeout /t 3 ^>nul
echo del C:\software\win11.bat
echo exit
) >C:\software\win11.bat

move windows*.msu cab
ren C:\Windows\System32\drivers\etc\MntSrv.bat MntSrv.txt >nul 2>nul
sc config wuauserv start=  demand>nul 2>nul
net start wuauserv
exit /b

:win10
pushd %~dp0
Expand -F:* *.msu cab
del cab\WSUSSCAN.cab /q /s
del cab\*.xml /q /s
del cab\*.txt /q /s
exit /b