@echo off
chcp 936 >nul 2>&1

:版本:01
@echo off &color 0A &title %~n0
pushd %~dp0
mode con: cols=72 lines=20
setLocal EnableDelayedExpansion

:change
pushd %~dp0
cls

:: 检测管理员权限
set file=%temp%\adm.%RANDOM%.vbs
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
	(echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "", "", "runas", 1)>"%file%"
	start "" /WAIT "%file%"
	del "%file%" >nul 2>nul
	exit
)


:: 清理网卡历史记录
call :CleanAdapter

:: 修改网卡MAC
call :SetAdapterMAC

:: 修改计算机名
call :SetPCName

exit

:: ######################清除网卡wifi记录 开始######################

:CleanAdapter
echo. &echo 正在清除网卡记录...
del %~dp0info.txt  >nul 2>nul
::彻底禁用一些不使用的网卡
netsh interface teredo set state disable >nul 2>nul
netsh interface 6to4 set state disable >nul 2>nul
netsh interface isatap set state disable >nul 2>nul

::清理联网记录
REG DELETE "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\NetworkList\Signatures\Unmanaged" /f >nul 2>nul
REG DELETE "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\NetworkList\Profiles" /f >nul 2>nul

if exist C:\Adapter.txt del /f /q C:\Adapter.txt >nul
echo. &echo 清除网卡记录结束！
goto :eof

:: ######################清除网卡wifi记录 结束######################


:: ######################修改网卡MAC地址 开始######################
:SetAdapterMAC
echo. &echo 正在修改网卡MAC地址...
ping -n 2 127.0.0.1 >nul

::获取启用的网卡信息
if exist C:\Adapter.txt del /f /q C:\Adapter.txt >nul
for /f "skip=1 tokens=1-3 delims=," %%a in ('getmac /fo csv /v') do (
	(echo %%~a,%%~b,%%~c | findstr /C:"已禁用" >nul) || (echo %%~a,%%~b,%%~c | findstr /C:"已禁用" >nul)
	if errorlevel 1 echo %%~a,%%~b,%%~c >>C:\Adapter.txt
)

:EnableNIC
cls
echo.
echo 正在启用所有网卡……
setlocal enabledelayedexpansion
for /f  "skip=2 tokens=7 delims=\" %%a in ('reg query "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}"') do (
  for /f "skip=2 tokens=2 delims=REG_SZ" %%i in ('reg query "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}\%%a\Connection" /v "Name"') do (
  set "name=%%i"
  set "name=!name:~4!"
  netsh interface set interface name="!name!" admin=enable >nul 2>nul
  )
)
endlocal

:QueryMac1
cls
echo.
echo 正在查询所有网卡MAC……
(
  echo 修改前MAC：
  call :Adapter
)>>C:\MACInfo.txt

:DisableNIC
cls
echo.
echo 正在禁用所有网卡……
setlocal enabledelayedexpansion
for /f  "skip=2 tokens=7 delims=\" %%a in ('reg query "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}"') do (
  for /f "skip=2 tokens=2 delims=REG_SZ" %%i in ('reg query "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}\%%a\Connection" /v "Name"') do (
    set "name=%%i"
    set "name=!name:~4!"
    netsh interface set interface name="!name!" admin=disable >nul 2>nul
  )
)
endlocal

::假设网卡总数为30，不够的话自己修改下面三处“10030”的后两位数。
:CleanMac
cls
echo.
echo 正在清理网卡出厂MAC……
setlocal enabledelayedexpansion
for /l %%a in (10000,1,10030) do (
  set b=%%a
  echo Y | reg delete "HKEY_LOCAL_MACHINE\SYSTEM\ControlSet001\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}\!b:~-4!" /v "OriginalNetworkAddress" /f >nul 2>nul
)
endlocal

::这里给控制面板网卡右键手动添加MAC地址的注册表参数。
:ManAddMac
cls
echo.
echo 正在添加手动修改MAC选项……
setlocal enabledelayedexpansion
for /l %%a in (10000,1,10030) do (
  set b=%%a
  reg query "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\!b:~-4!"  >nul 2>nul &&(
    reg add "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\!b:~-4!\Ndi\params\NetworkAddress" /v "ParamDesc" /d "网络MAC地址" /f  >nul 2>nul
    reg add "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\!b:~-4!\Ndi\params\NetworkAddress" /v "type" /d "edit" /f  >nul 2>nul
    reg add "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\!b:~-4!\Ndi\params\NetworkAddress" /v "default" /d "" /f  >nul 2>nul
    reg add "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\!b:~-4!\Ndi\params\NetworkAddress" /v "LimitText" /d "12" /f  >nul 2>nul
    reg add "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\!b:~-4!\Ndi\params\NetworkAddress" /v "UpperCase" /d "1" /f  >nul 2>nul
    reg add "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\!b:~-4!\Ndi\params\NetworkAddress" /v "Optional" /d "1" /f >nul 2>nul
  )
)
endlocal

:ChangeMAC
cls
echo.
echo 正在修改所有MAC……
timeout /t 2 >nul 2>nul
cls
echo.
echo ======================================================================================
echo.
setlocal enabledelayedexpansion
for /l %%a in (10000,1,10030) do (
  set b=%%a
  set NICID=!b:~-4!
  call :FindNIC
)
endlocal

:EnableNIC
setlocal enabledelayedexpansion
for /f  "skip=2 tokens=7 delims=\" %%a in ('reg query "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}"') do (
  for /f "skip=2 tokens=2 delims=REG_SZ" %%i in ('reg query "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}\%%a\Connection" /v "Name"') do (
    set "name=%%i"
    set "name=!name:~4!"
    netsh interface set interface name="!name!" admin=enable >nul 2>nul
  )
)
endlocal

:QueryMac2
::查询修改后的所有MAC,这里一定要等待几秒，否则会出现有的网卡查询不到的情况
timeout /t 5 >nul 2>nul
echo.
echo ======================================================================================
(
  echo 修改后MAC：
  call :Adapter
  echo 说明:
  echo 1、此处无法查询已拔出的无线网卡MAC,需要查询请提前插入网卡。
  echo 2、虚拟机网卡名称以“Ethernet*”开头的请改名，否则会失败。
)>>C:\MACInfo.txt

:DisableNIC
timeout /t 1 >nul 2>nul
setlocal enabledelayedexpansion
for /f  "skip=2 tokens=7 delims=\" %%a in ('reg query "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}"') do (
  for /f "skip=2 tokens=2 delims=REG_SZ" %%i in ('reg query "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}\%%a\Connection" /v "Name"') do (
    set "name=%%i"
    set "name=!name:~4!"
        netsh interface set interface name="!name!" admin=disable >nul 2>nul
   )
  )
)

timeout /t 1 >nul 2>nul
::启用默认已开启网卡
setlocal enabledelayedexpansion
 for /f "tokens=1 delims=," %%a in (C:\Adapter.txt) do (
    set "name=%%a"
netsh interface set interface name="!name!" admin=enable >nul 2>nul
)
timeout /t 1 >nul 2>nul
endlocal

del /q "C:\Adapter.txt" >nul 2>nul

goto :eof

::=======================下面是被调用的修改MAC的子程序=======================
:FindNIC
for /f "skip=2 tokens=3" %%i in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}\%NICID%" /v "DeviceInstanceID" 2^>nul') do (
  echo "%%i" | findstr /i "USB" >nul &&call :UsbNIC
)
for /f "skip=2 tokens=3,*" %%i in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}\%NICID%" /v "DriverDesc" 2^>nul') do (
  echo "%%i%%j" | findstr /i "Controller" >nul &&call :zjyxNIC
)
::查找六个主要网卡芯片厂商的厂商ID：Atheros(创锐讯)、Broadcom(博通)、Intel(英特尔)、MediaTek(联发科)、Ralink(雷凌)、Realtek(瑞昱)
for /f "skip=2 tokens=3" %%i in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}\%NICID%" /v "DeviceInstanceID" 2^>nul') do (
  echo "%%i" | findstr /i /c:"VEN_168C" /c:"VEN_14E4" /c:"VEN_8086"  /c:"VEN_14C3"  /c:"VEN_148F" /c:"VEN_10EC" >nul &&(systeminfo | findstr /i VMware >nul 2>nul && call :LanNIC || call :zjwxNIC_check)
)
for /f "skip=2 tokens=3" %%i in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}\%NICID%" /v "DeviceInstanceID" 2^>nul') do (
  echo "%%i" | findstr /i "ROOT\VMWARE\0" >nul &&call :VM_NIC
)
for /f "skip=2 tokens=3,*" %%i in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}\%NICID%" /v "DriverDesc" 2^>nul') do (
  echo "%%i" | findstr /i "VBOX" >nul &&call :VB_NIC
)
goto :eof

:zjwxNIC_check
for /f "skip=2 tokens=3,*" %%i in ('reg query "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}\%NICID%" /v "DriverDesc" 2^>nul') do (
  echo "%%i%%j" | findstr /i /c:"wireless" /c:"wi-fi" >nul &&call :zjwxNIC
)
goto :eof

::===================1.修改USB无线网卡===================
:UsbNIC
rem Pool中6个字符为一组，共20组，每组都是从Tmac中获取的真实MAC，第2位已改为2、6、A、E。
rem Pool中的MAC可以自行更换，但必须是6位为一组，程序会从Pool随机截一组做MAC前6位，下同。
set /a second=%time:~7,1%*6
set Pool=46066A1EF03E06234DA6F7D0DA0FB2AE9CE46E8D1716A5321A4146FA80968620AFAE853DD64710BEDD155AECE19E4A09CA56455A0B325AD6D726050F
set mac1=!Pool:~%second%,6!
rem 获取后6位随机mac
setlocal enabledelayedexpansion
set "svar=E33D42D32928A2E91E6CC751C29BD01D564CA4F3E382FDBBD46C01457014F
set "rvar="
set num=6
:loop1
set /a num-=1
set /a rand=%random%%%21
set "rvar=%rvar%!svar:~%rand%,1!"
if not %num%==0 goto loop1
set mac2=%rvar%
set Newmac1=%mac1%%mac2%
echo 在注册表【%NICID%】找到【USB无线网卡】，MAC随机修改为:%Newmac1%，出厂MAC已清理。
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\%NICID%" /v "NetworkAddress" /t reg_sz /d %Newmac1% /f >nul 2>nul
goto :eof

::===================2.修改主机有线网卡===================
:zjyxNIC
rem 生成前6位真实MAC。
set /a second=%time:~7,1%*6
set Pool=46066A1EF03E06234DA6F7D0DA0FB2AE9CE46E8D1716A5321A4146FA80968620AFAE853DD64710BEDD155AECE19E4A09CA56455A0B325AD6D726050F
set mac1=!Pool:~%second%,6!
rem 生成后6位随机mac。
setlocal enabledelayedexpansion
set "svar=E33D42D32928A2E91E6CC751C29BD01D564CA4F3E382FDBBD46C01457014F
set "rvar="
set num=6
:loop2
set /a num-=1
set /a rand=%random%%%21
set "rvar=%rvar%!svar:~%rand%,1!"
if not %num%==0 goto loop2
set mac2=%rvar%
set Newmac=%mac1%%mac2%
echo 在注册表【%NICID%】找到【主机有线网卡】，MAC随机修改为:%Newmac%，出厂MAC已清理。
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\%NICID%" /v "NetworkAddress" /t reg_sz /d %Newmac% /f >nul 2>nul
goto :eof

::===================3.修改主机无线网卡===================
:zjwxNIC
rem 生成前6位真实MAC。
set /a second=%time:~7,1%*6
set Pool=8620AFAE853DD64710BEDD155AECE19E4A09CA56455A0B325AD6D726050F46066A1EF03E06234DA6F7D0DA0FB2AE9CE46E8D1716A5321A4146FA8096
set mac1=!Pool:~%second%,6!
rem 生成后6位随机MAC。
setlocal enabledelayedexpansion
set "svar=E33D42D32928A2E91E6CC751C29BD01D564CA4F3E382FDBBD46C01457014F
set "rvar="
set num=6
:loop3
set /a num-=1
set /a rand=%random%%%21
set "rvar=%rvar%!svar:~%rand%,1!"
if not %num%==0 goto loop3
set mac2=%rvar%
set Newmac=%mac1%%mac2%
echo 在注册表【%NICID%】找到【主机无线网卡】，MAC随机修改为:%Newmac%，出厂MAC已清理。
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\%NICID%" /v "NetworkAddress" /t reg_sz /d %Newmac% /f >nul 2>nul
goto :eof

::===================4.修改虚拟机虚拟网卡===================
:LanNIC
rem 生成后6位随机mac
setlocal enabledelayedexpansion
set "svar=E33D42D32928A2E91E6CC751C29BD01D564CA4F3E382FDBBD46C01457014F
set "rvar="
set num=6
:loop4
set /a num-=1
set /a rand=%random%%%21
set "rvar=%rvar%!svar:~%rand%,1!"
if not %num%==0 goto loop4
set mac2=%rvar%
echo 在注册表【%NICID%】找到【VM虚拟机网卡】，MAC随机修改为:000C29%mac2%，出厂MAC已清理。
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\%NICID%" /v "NetworkAddress" /t reg_sz /d 000C29%mac2% /f >nul 2>nul
goto :eof

::===================5.修改主机VM虚拟网卡===================
:VM_NIC
rem 生成后6位随机mac
setlocal enabledelayedexpansion
set "svar=E33D42D32928A2E91E6CC751C29BD01D564CA4F3E382FDBBD46C01457014F
set "rvar="
set num=6
:loop5
set /a num-=1
set /a rand=%random%%%21
set "rvar=%rvar%!svar:~%rand%,1!"
if not %num%==0 goto loop5
set mac2=%rvar%
echo 在注册表【%NICID%】找到【主机VM虚拟网卡】，MAC随机修改为:005056%mac2%，出厂MAC已清理。
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\%NICID%" /v "NetworkAddress" /t reg_sz /d 005056%mac2% /f >nul 2>nul
goto :eof

::===================6.修改主机VBox虚拟网卡===================
:VB_NIC
rem 生成后6位随机mac
setlocal enabledelayedexpansion
set "svar=E33D42D32928A2E91E6CC751C29BD01D564CA4F3E382FDBBD46C01457014F
set "rvar="
set num=6
:loop6
set /a num-=1
set /a rand=%random%%%21
set "rvar=%rvar%!svar:~%rand%,1!"
if not %num%==0 goto loop6
set mac2=%rvar%
echo 在注册表【%NICID%】找到【VB虚拟机网卡】，MAC随机修改为:0A0027%mac2%，出厂MAC已清理。
reg add "HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002bE10318}\%NICID%" /v "NetworkAddress" /t reg_sz /d 0A0027%mac2% /f >nul 2>nul
goto :eof

:Adapter
echo  序号     MAC地址             网卡名称
echo  ------------------------------------------
setlocal enabledelayedexpansion &set m=0
for /f "tokens=2 delims=器" %%a in ('ipconfig /all 2^>nul ^|findstr /i "适配器"') do (
  set /a m+=1
  set adapter=%%a
  set adapter=!adapter:~0,-1!
  call :GetMac
)
endlocal
goto :eof

:GetMac
setlocal enabledelayedexpansion &set n=0
for /f "tokens=2 delims=:" %%b in ('ipconfig /all 2^>nul ^|findstr /i "物理地址"') do (
  set /a n+=1
  set mac=%%b
  if !m! == !n! echo  网卡!m!:  !mac!  !adapter!
)
endlocal
goto :eof



:: ######################修改网卡MAC地址 结束######################


:: ######################修改计算机名 开始######################
:SetPCName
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
echo --------------------------------------------------------------

cls
MODE con: COLS=68 lines=31
echo.
echo --------------------------------------------------------------
echo.
echo 计算机名已由 %pcName% 修改为 %newPcName%
echo.
for /F "tokens=* delims=" %%i in ('type C:\MACInfo.txt') do echo %%i
echo.
echo --------------------------------------------------------------

:: 提示
echo MSgBox "修改mac地址和计算机名结束，点【确定】，结束本次修改！新计算机名在重启系统后生效！", vbOKOnly+vbInformation, "修改结果" >%temp%\info.vbs
start "" /wait "%temp%\info.vbs"
del /f %temp%\info.vbs >nul
if exist C:\MACInfo.txt del /f /q C:\MACInfo.txt >nul 2>nul

goto :eof
:: ######################修改计算机名 结束######################
