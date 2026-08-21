@echo off
chcp 936 >nul 2>&1

:版本:01
@echo off &color 0A &title %~n0
pushd %~dp0
mode con: cols=72 lines=20
setLocal EnableDelayedExpansion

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
:: 获取当前计算机名
set pcName=%computername%
echo. &echo 正在修改计算机名……
ping -n 3 127.0.0.1 >nul

:: 随机获取一个新计算机名
set num_c=0
for /F "eol=; tokens=1" %%i in ('type %~dp0bin\计算机名称.ini') do (
	echo %%i | findstr /i ".*" >nul && (
		set "getPcname=%%i"
		set /a num_c+=1
		set "#c!num_c!=!getPcname!"
	)
)
set /a rand_c=%random%%%%num_c%+1
set "newPcName=!#c%rand_c%!"

:: 修改计算机名
reg add "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Group Policy\DataStore\Machine\0" /v "szName" /t REG_SZ /d "%newPcName%" /f >nul 2>nul
reg add "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Group Policy\DataStore\Machine\0" /v "szTargetName" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" /v "DefaultDomainName" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" /v "AltDefaultDomainName" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_LOCAL_MACHINE\SYSTEM\ControlSet001\Control\ComputerName\ActiveComputerName" /v "ComputerName" /t REG_SZ /d "%newPcName%" /f >nul 2>nul
reg add "HKEY_LOCAL_MACHINE\SYSTEM\ControlSet001\Control\ComputerName\ComputerName" /v "ComputerName" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_LOCAL_MACHINE\SYSTEM\ControlSet001\Services\Tcpip\Parameters" /v "NV Hostname" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_LOCAL_MACHINE\SYSTEM\ControlSet001\Services\Tcpip\Parameters" /v "Hostname" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_LOCAL_MACHINE\SYSTEM\ControlSet002\Control\ComputerName\ComputerName" /v "ComputerName" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\ComputerName\ComputerName" /v "ComputerName" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\ComputerName\ActiveComputerName" /v "ComputerName" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters" /v "NV Hostname" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters" /v "Hostname" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
reg add "HKEY_USERS\S-1-5-18\Software\Microsoft\Windows\ShellNoRoam" /v "@" /t REG_SZ /d "%newPcName%" /f >nul 2>NUL
echo.
echo 计算机名已由 %pcName% 修改为 %newPcName%
echo.
echo 修改计算机名结束！5秒后自动退出
timeout /t 5
exit
