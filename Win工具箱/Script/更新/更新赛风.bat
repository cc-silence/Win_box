@echo off
chcp 936 >nul
::版本:02
set date0=%date:~5,2%%date:~8,2%

xcopy "%userprofile%\Downloads\软件下载%date0%\psiph*.exe" "%userprofile%\Desktop\" /r /y >nul 2>nul
CD %userprofile%\Desktop
title %~n0 & color 0a
MODE con: COLS=60 lines=28
ECHO.

IF NOT EXIST "psiph*.exe" ECHO.&ECHO 未检测到赛风软件，请先将“psiph*.exe”复制到桌面上并重新操作 &echo 10秒后自动退出…… &timeout /t 10 &exit

echo.
call :SingleSoftSig psiph*.exe
if errorlevel 1 (
    echo.
    echo [错误] 软件数字签名异常，已停止更新。
    echo 请重新下载官方安装包并确认文件完整后再试。
    echo.
    timeout /t 10
    exit /b 1
)

MODE con: COLS=60 lines=28
echo.
if exist "C:\software\temp" rd /s /q "C:\software\temp" 
md "C:\software\temp"
if not exist "C:\software\saifeng" md "C:\software\saifeng"
xcopy "%userprofile%\Desktop\psiph*.exe" "C:\software\saifeng" /f /r /y >nul
xcopy "%userprofile%\Desktop\psiph*.exe" "C:\software\temp" /f /r /y >nul
for /f "tokens=* delims=" %%i in ('dir /a /b "C:\software\temp"') do (
    set filename=%%i
)

rd /s /q "C:\software\temp"

IF EXIST "C:\software\simproxy\simproxy.exe" (
    SET Process=psiphon-tunnel-core.exe
    CALL :KillProcess
    ren "%userprofile%\Desktop\%filename%" psiphon3.exe
    if not exist "C:\software\simproxy\proxy\psiphon" md "C:\software\simproxy\proxy\psiphon"
    xcopy "%userprofile%\Desktop\psiphon3.exe" "C:\software\simproxy\proxy\psiphon" /f /r /y >nul
    ECHO SimProxy中的赛风已更新……
) ELSE (
    ECHO 没有安装SimProxy,3秒后自动退出
        timeout /t 3
)

DEL /q psiph*.exe

echo.
echo 正在桌面创建快捷方式
call :kuaijiefangshi

echo.
echo 请自行设置赛风代理以及相关选项，10秒后自动退出
ECHO.
timeout /t 10

exit


:KillProcess
REM --------------------关闭进程 开始--------------------
ECHO.
:CheckProcess
tasklist | find /i "%Process%" >nul && goto NoQuitProcess & goto KillProcessOver
:NoQuitProcess
echo 请关闭所有FQ软件再更新，请按任意键继续
pause >nul
exit
:KillProcessOver
ECHO.
REM --------------------关闭进程 结束--------------------
goto :eof

:: #========== 检查单个软件数字签名 ==========#
:SingleSoftSig

PowerShell -Command "& { $host.UI.RawUI.BufferSize = new-object System.Management.Automation.Host.Size(100,40);$item = dir '%~1';Write-Host "`n正在检查 $($item.Name) 的数字签名...";$sig=Get-AuthenticodeSignature $item.FullName;if ( $sig.Status -eq 'Valid' ){Write-Host "`n此数字签名正常" -ForegroundColor Green;exit 0} else {Write-Host "`n此数字签名异常" -ForegroundColor Red;exit 1}}"
exit /b %errorlevel%
:: #=====  数字签名 ===== 检查结束 ==========#


:kuaijiefangshi
set Program=C:\software\saifeng\%filename%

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
