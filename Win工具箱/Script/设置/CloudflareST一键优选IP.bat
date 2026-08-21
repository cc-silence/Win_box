@echo off
chcp 936 >nul
:版本:2.3
@echo off &title %~n0 &color 0a
pushd %~dp0
setLocal EnableDelayedExpansion
set "CF_EXE=%~dp0bin\cfst\cfst.exe"
set "CF_FIREWALL_RULE=WinToolbox CloudflareST Temporary"
set "CF_GPO_RULES_KEY=HKLM\SOFTWARE\Policies\Microsoft\WindowsFirewall\FirewallRules"
set "CF_IPSEC_RULE=WinToolbox CloudflareST Temporary TCP 443"
set "CF_IPSEC_FILTER=WinToolbox CloudflareST Temporary TCP 443"
set "CF_IPSEC_ACTION=WinToolbox CloudflareST Temporary Permit"
set "CF_CREATED_FIREWALL="
set "CF_CREATED_IPSEC_RULE="
set "CF_CREATED_IPSEC_FILTER="
set "CF_CREATED_IPSEC_ACTION="
set "CF_STATE_DIR=%LOCALAPPDATA%\WinToolbox\network-guard"
set "CF_STATE_FILE=%CF_STATE_DIR%\cloudflarest_network_guard.cmd"
set "CF_CLEANUP_ONLY="
set "CF_DESKTOP_PATH="

if /i "%~1"=="--self-test" (
    call :ResolveDesktopPath
    if not exist "!CF_DESKTOP_PATH!" (
        echo SELF_TEST_DESKTOP_INVALID=!CF_DESKTOP_PATH!
        exit /b 2
    )
    echo SELF_TEST_OK=CloudflareST Desktop=!CF_DESKTOP_PATH!
    exit /b 0
)
if /i "%~1"=="--cleanup" set "CF_CLEANUP_ONLY=1"
if /i "%~1"=="--elevated" (
    if /i "%~2"=="--cleanup" set "CF_CLEANUP_ONLY=1"
    if /i "%~2"=="--desktop" set "CF_DESKTOP_PATH=%~3"
)
if not defined CF_CLEANUP_ONLY if not defined CF_DESKTOP_PATH call :ResolveDesktopPath

fltmc >nul 2>nul
if errorlevel 1 (
    call :ElevateSelf
    exit /b %errorlevel%
)
if defined CF_CLEANUP_ONLY (
    call :RecoverStaleNetwork
    exit /b %errorlevel%
)
call :RecoverStaleNetwork
REM mode con: cols=100 lines=30

:: 定义时间标签，格式：日期_时间，如：1224_13:25
set dt=%date:~5,2%月%date:~8,2%日%time:~0,5%

:: 检测优选程序配置
dir /b /a-d "%~dp0bin" >nul 2>nul || md "%~dp0bin" >nul
dir /b /a-d "%~dp0bin\ip.txt" >nul 2>nul || call :GenIPList
dir /b /a-d "%~dp0bin\nircmd.exe" >nul 2>nul || call :GenNircmd
if not exist "%CF_EXE%" echo 请先将CloudflareST.exe复制到bin文件夹内,按任意键退出！ & pause >nul &exit

dir /b /a-d "%~dp0bin\result.csv" >nul 2>nul && del /f "%~dp0bin\result.csv" >nul 2>nul

:: 同一程序并发运行会让先结束的实例提前撤销临时规则，因此明确拒绝第二次启动。
tasklist /fi "imagename eq CloudflareST.exe" /nh 2>nul | findstr /i /c:"CloudflareST.exe" >nul
if not errorlevel 1 (
    echo 检测到 CloudflareST 已在运行，请等待当前优选完成后再试。
    pause >nul
    exit /b 1
)

:: 本机 GPO 禁止本地规则合并，且 IPsec 会拦截 TCP 443；必须在启动前临时放行。
echo 正在准备网络环境，请稍候……
call :PrepareNetwork
if errorlevel 1 (
    echo 临时网络规则创建失败，未启动 CloudflareST。请确认管理员授权后重试。
    pause >nul
    exit /b 1
)

::检测用户文件夹
reg ADD HKCU\SOFTWARE\Sysinternals\sigcheck /v EulaAccepted /t REG_DWORD /d 0x1 /f >nul 2>nul
:: 桌面路径在提权前取得；即使 UAC 使用其他管理员账户，结果仍保存到启动者桌面。
if not defined CF_DESKTOP_PATH call :ResolveDesktopPath
set "dir=%CF_DESKTOP_PATH%"
ECHO.

:Begin
:: 自动按回车，处理优选结果
"%~dp0bin\nircmd.exe" cmdwait 1000 sendkeypress enter

::运行CloudflareST程序
"%CF_EXE%" -n 500 -t 4 -tp 443 -dn 20 -dt 5 -p 20 -url https://speed.cloudflare.com/__down?bytes=99999999 -f "%~dp0bin\ip.txt" -o "%~dp0bin\result.csv"
set "CF_EXIT_CODE=%errorlevel%"



::检测result.csv文件
if not exist "%~dp0bin\result.csv" (echo. &echo 糟糕！优选失败，请检查网络连接是否正常！按任意键退出！ &pause >nul &exit /b %CF_EXIT_CODE%)

cls
echo.
echo 正在处理优选结果，请稍候……
ping -n 2 127.0.0.1 >nul

::将本次处理结果写入另一个文件
echo. >>"%~dp0优选结果.txt"
echo 本次优选时间：%dt% >>"%~dp0优选结果.txt"
echo ---------------------------------------------------- >>"%~dp0优选结果.txt"
echo IP地址               IP延迟        下载速度(MB/s) >>"%~dp0优选结果.txt"
for /F "skip=1 tokens=1-6 delims=," %%a in ('type "%~dp0bin\result.csv"') do (
	echo %%a         %%e           %%f >>"%~dp0优选结果.txt"
)

cls
echo.
echo 处理完成，可以查看“优选结果.txt”文档
ping -n 3 127.1 >nul
echo.
echo 导出速度较好的IP
echo.
ping -n 3 127.1 >nul
:: 定义下载速度大于0.2的节点
set speed=0.1
set "output=速度较好的节点_%date:~5,2%月%date:~8,2%日%time:~0,2%点%time:~3,2%分.txt"
echo IP地址 >"%~dp0%output%"
for /F "skip=1 tokens=1-6 delims=," %%a in ('type "%~dp0bin\result.csv"') do (
	if %%~f geq !speed! (
		echo %%~a >>"%~dp0%output%"
		echo 节点 %%~a 速度超过!speed!M/S，已导出！
	)
)
echo.
del /q "%~dp0bin\result.csv" >nul 2>nul
timeout /t 1 >nul
set "COPY_OK=1"
copy /y "%~dp0优选结果.txt" "%dir%" >nul 2>nul || set "COPY_OK="
copy /y "%~dp0速度较好的节点_*.txt" "%dir%" >nul 2>nul || set "COPY_OK="
if defined COPY_OK (
    del /q "%~dp0优选结果.txt" >nul 2>nul
    del /q "%~dp0速度较好的节点_*.txt" >nul 2>nul
    echo 本次优选完成，结果已保存到桌面：%dir%
    echo     %dir%\优选结果.txt
    echo     %dir%\速度较好的节点_*.txt
) else (
    echo 保存到桌面失败，结果保留在脚本目录：%~dp0
)
echo 正在恢复网络设置，请稍候……
call :CleanupNetwork
pause >nul
exit


::------------------- 临时网络规则 -------------------

:: 仅在当前进程未提权时请求一次 UAC，提权副本运行完整优选流程。
:ElevateSelf
set "CF_ELEVATE_ARGS=--elevated"
if defined CF_CLEANUP_ONLY (
    set "CF_ELEVATE_ARGS=--elevated --cleanup"
) else (
    set "CF_ELEVATE_ARGS=--elevated --desktop ""%CF_DESKTOP_PATH%"""
)
set "CF_ELEVATE_VBS=%TEMP%\wintoolbox_cloudflarest_uac_%RANDOM%.vbs"
> "%CF_ELEVATE_VBS%" echo Set Shell = CreateObject("Shell.Application")
>> "%CF_ELEVATE_VBS%" echo Shell.ShellExecute "cmd.exe", "/d /s /c call ""%~f0"" %CF_ELEVATE_ARGS%", "", "runas", 1
cscript.exe //nologo "%CF_ELEVATE_VBS%" >nul 2>nul
set "CF_ELEVATE_EXIT=%errorlevel%"
del /f /q "%CF_ELEVATE_VBS%" >nul 2>nul
if "%CF_ELEVATE_EXIT%"=="0" exit /b 0
echo 无法请求管理员权限，CloudflareST 未启动。
exit /b 1

:: 提权前从当前登录用户配置读取桌面目录，避免 UAC 管理员账户改变保存位置。
:ResolveDesktopPath
set "CF_DESKTOP_PATH="
for /f "tokens=2,*" %%A in ('reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders" /v Desktop 2^>nul ^| findstr /i /c:"Desktop"') do set "CF_DESKTOP_PATH=%%B"
call set "CF_DESKTOP_PATH=%%CF_DESKTOP_PATH%%"
if not defined CF_DESKTOP_PATH set "CF_DESKTOP_PATH=%USERPROFILE%\Desktop"
if not exist "%CF_DESKTOP_PATH%" set "CF_DESKTOP_PATH=%USERPROFILE%\Desktop"
exit /b 0

:: 创建 CloudflareST 本次运行所需的有效防火墙和 IPsec 放行规则。
:: 不修改已存在的规则；只有本次创建成功的对象才会在结束时删除。
:PrepareNetwork
echo 正在检查临时防火墙规则……
call :EnsureFirewallRule
if errorlevel 1 (
    call :CleanupNetwork
    exit /b 1
)
call :EnsureIpsecRule
if errorlevel 1 (
    call :CleanupNetwork
    exit /b 1
)
exit /b 0

:: 任一配置文件禁止本地规则合并时，必须写入 GPO 防火墙规则库。
:DetectGpoLock
for %%P in (DomainProfile PrivateProfile PublicProfile) do (
    reg query "HKLM\SOFTWARE\Policies\Microsoft\WindowsFirewall\%%P" /v AllowLocalPolicyMerge 2>nul | findstr /i "0x0" >nul
    if not errorlevel 1 exit /b 0
)
exit /b 1

:EnsureFirewallRule
call :DetectGpoLock
if errorlevel 1 goto :EnsureLocalFirewallRule

reg query "%CF_GPO_RULES_KEY%" 2>nul | findstr /i /c:"Name=%CF_FIREWALL_RULE%" | findstr /i /c:"App=%CF_EXE%" >nul
if not errorlevel 1 exit /b 0
echo 正在添加临时防火墙规则……
call :MakeGuid
if not defined CF_GUID exit /b 1
set "CF_GPO_VALUE=v2.30|Action=Allow|Active=TRUE|Dir=Out|App=%CF_EXE%|Name=%CF_FIREWALL_RULE%|Desc=Temporary CloudflareST outbound rule created by WinToolbox|"
set "CF_GPO_VALUE_NAME={%CF_GUID%}"
reg add "%CF_GPO_RULES_KEY%" /v "%CF_GPO_VALUE_NAME%" /d "%CF_GPO_VALUE%" /f >nul 2>nul
if errorlevel 1 exit /b 1
set "CF_CREATED_FIREWALL=gpo"
call :SaveNetworkState
echo 正在刷新网络策略……
gpupdate /target:computer /force >nul 2>nul
if errorlevel 1 exit /b 1
exit /b 0

:EnsureLocalFirewallRule
netsh advfirewall firewall show rule name="%CF_FIREWALL_RULE%" 2>nul | findstr /i /c:"%CF_FIREWALL_RULE%" >nul
if not errorlevel 1 exit /b 0
echo 正在添加临时防火墙规则……
netsh advfirewall firewall add rule name="%CF_FIREWALL_RULE%" description="Temporary CloudflareST outbound rule created by WinToolbox" program="%CF_EXE%" profile=any dir=out action=allow enable=yes >nul
if errorlevel 1 exit /b 1
set "CF_CREATED_FIREWALL=local"
call :SaveNetworkState
exit /b 0

:MakeGuid
set "CF_GUID="
for /l %%N in (1,1,32) do (
    set /a CF_DIGIT=!random! %% 10
    set "CF_GUID=!CF_GUID!!CF_DIGIT!"
)
set "CF_GUID=!CF_GUID:~0,8!-!CF_GUID:~8,4!-!CF_GUID:~12,4!-!CF_GUID:~16,4!-!CF_GUID:~20,12!"
exit /b 0

:: IPsec 旧式策略不能按程序限定，只临时放行本次测速期间的 TCP 443。
:EnsureIpsecRule
echo 正在检查 TCP 443 临时放行规则……
set "CF_IPSEC_POLICY_REG="
set "CF_IPSEC_POLICY_NAME="
for /f "tokens=2,*" %%A in ('reg query "HKLM\SOFTWARE\Policies\Microsoft\Windows\IPSec\Policy\Local" /v ActivePolicy 2^>nul ^| findstr /i /c:"ActivePolicy"') do set "CF_IPSEC_POLICY_REG=%%B"
if not defined CF_IPSEC_POLICY_REG exit /b 0
for /f "tokens=2,*" %%A in ('reg query "HKLM\%CF_IPSEC_POLICY_REG%" /v ipsecName 2^>nul ^| findstr /i /c:"ipsecName"') do set "CF_IPSEC_POLICY_NAME=%%B"
if not defined CF_IPSEC_POLICY_NAME exit /b 1
netsh ipsec static show all 2>nul | findstr /i /c:"%CF_IPSEC_RULE%" >nul
if not errorlevel 1 exit /b 0

echo 正在添加 TCP 443 临时放行规则……
netsh ipsec static show filteraction name="%CF_IPSEC_ACTION%" 2>nul | findstr /i /c:"%CF_IPSEC_ACTION%" >nul
if errorlevel 1 (
    netsh ipsec static add filteraction name="%CF_IPSEC_ACTION%" action=permit >nul
    if errorlevel 1 exit /b 1
    set "CF_CREATED_IPSEC_ACTION=1"
    call :SaveNetworkState
)
netsh ipsec static show all 2>nul | findstr /i /c:"%CF_IPSEC_FILTER%" >nul
if errorlevel 1 (
    netsh ipsec static add filter filterlist="%CF_IPSEC_FILTER%" srcaddr=me dstaddr=any protocol=TCP dstport=443 >nul
    if errorlevel 1 exit /b 1
    set "CF_CREATED_IPSEC_FILTER=1"
    call :SaveNetworkState
)
netsh ipsec static add rule name="%CF_IPSEC_RULE%" policy="%CF_IPSEC_POLICY_NAME%" filterlist="%CF_IPSEC_FILTER%" filteraction="%CF_IPSEC_ACTION%" activate=yes >nul
if errorlevel 1 exit /b 1
set "CF_CREATED_IPSEC_RULE=1"
call :SaveNetworkState
exit /b 0

:: 将本次创建对象写到用户可写临时目录，异常中断后下次启动可准确清理。
:SaveNetworkState
if not exist "%CF_STATE_DIR%" md "%CF_STATE_DIR%" >nul 2>nul
(
    echo set "CF_CREATED_FIREWALL=%CF_CREATED_FIREWALL%"
    echo set "CF_CREATED_IPSEC_RULE=%CF_CREATED_IPSEC_RULE%"
    echo set "CF_CREATED_IPSEC_FILTER=%CF_CREATED_IPSEC_FILTER%"
    echo set "CF_CREATED_IPSEC_ACTION=%CF_CREATED_IPSEC_ACTION%"
    echo set "CF_GPO_VALUE_NAME=%CF_GPO_VALUE_NAME%"
    echo set "CF_IPSEC_POLICY_NAME=%CF_IPSEC_POLICY_NAME%"
)>"%CF_STATE_FILE%"
exit /b 0

:: 只有存在本脚本上次写入的状态文件时才恢复，绝不扫描或删除系统原有规则。
:RecoverStaleNetwork
if not exist "%CF_STATE_FILE%" exit /b 0
call "%CF_STATE_FILE%"
call :CleanupNetwork
exit /b %errorlevel%

:: 仅删除本次创建的规则，系统原有或异常遗留规则都保持不动。
:CleanupNetwork
if /i "%CF_CREATED_FIREWALL%"=="gpo" (
    reg delete "%CF_GPO_RULES_KEY%" /v "%CF_GPO_VALUE_NAME%" /f >nul 2>nul
    gpupdate /target:computer /force >nul 2>nul
)
if /i "%CF_CREATED_FIREWALL%"=="local" netsh advfirewall firewall delete rule name="%CF_FIREWALL_RULE%" >nul 2>nul
if defined CF_CREATED_IPSEC_RULE netsh ipsec static delete rule name="%CF_IPSEC_RULE%" policy="%CF_IPSEC_POLICY_NAME%" >nul 2>nul
if defined CF_CREATED_IPSEC_FILTER netsh ipsec static delete filterlist name="%CF_IPSEC_FILTER%" >nul 2>nul
if defined CF_CREATED_IPSEC_ACTION netsh ipsec static delete filteraction name="%CF_IPSEC_ACTION%" >nul 2>nul
del /f /q "%CF_STATE_FILE%" >nul 2>nul
exit /b 0


:GenIPList
(
echo.-----BEGIN CERTIFICATE-----
echo.MTczLjI0NS40OC4wLzIwDQoxMDMuMjEuMjQ0LjAvMjINCjEwMy4yMi4yMDAuMC8y
echo.Mg0KMTAzLjMxLjQuMC8yMg0KMTQxLjEwMS42NC4wLzE4DQoxMDguMTYyLjE5Mi4w
echo.LzE4DQoxOTAuOTMuMjQwLjAvMjANCjE4OC4xMTQuOTYuMC8yMA0KMTk3LjIzNC4y
echo.NDAuMC8yMg0KMTk4LjQxLjEyOC4wLzE3DQoxNjIuMTU4LjAuMC8xNQ0KMTA0LjE2
echo.LjAuMC8xMw0KMTA0LjI0LjAuMC8xNA0KMTcyLjY0LjAuMC8xNw0KMTcyLjY0LjEy
echo.OC4wLzE4DQoxNzIuNjQuMTkyLjAvMTkNCjE3Mi42NC4yMjQuMC8yMg0KMTcyLjY0
echo.LjIyOS4wLzI0DQoxNzIuNjQuMjMwLjAvMjMNCjE3Mi42NC4yMzIuMC8yMQ0KMTcy
echo.LjY0LjI0MC4wLzIxDQoxNzIuNjQuMjQ4LjAvMjENCjE3Mi42NS4wLjAvMTYNCjE3
echo.Mi42Ni4wLjAvMTYNCjE3Mi42Ny4wLjAvMTYNCjEzMS4wLjcyLjAvMjI=
echo.-----END CERTIFICATE-----
)>"%~dp0bin\ip.b64"
pushd "%~dp0bin"
certutil -decode ip.b64 ip.txt >nul 2>&1
del /f /q ip.b64 >nul 2>&1
popd
goto :eof



:: 函数#生成nircmd
:GenNircmd
(
echo TVqQAAMAAAAEAAAA//8AALgAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAA8AAAAA4fug4AtAnNIbgBTM0hVGhpcyBwcm9ncmFtIGNhbm5v
echo dCBiZSBydW4gaW4gRE9TIG1vZGUuDQ0KJAAAAAAAAAC6Oe/j/liBsP5YgbD+WIGw
echo PVfesPxYgbAEe8Gw+liBsCR7nbDyWIGwBHuYsPxYgbA9V9yw7ViBsP5YgLDnWYGw
echo 2Z7zsONYgbDZnv2w/1iBsNme+bD/WIGwUmljaP5YgbAAAAAAAAAAAAAAAAAAAAAA
echo UEUAAEwBAwBVvrhcAAAAAAAAAADgAAMBCwEIAACwAAAAEAAAAPAAAOCeAQAAAAEA
echo ALABAAAAQAAAEAAAAAIAAAQAAAAAAAAABAAAAAAAAAAAwAEAABAAAAAAAAACAAAA
echo AAAQAAAQAAAAABAAABAAAAAAAAAQAAAAAAAAAAAAAACguAEACAIAAACwAQCgCAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAABVUFgwAAAAAADwAAAAEAAAAAAAAAAEAAAAAAAAAAAAAAAAAACAAADg
echo VVBYMQAAAAAAsAAAAAABAACiAAAABAAAAAAAAAAAAAAAAAAAQAAA4C5yc3JjAAAA
echo ABAAAACwAQAADAAAAKYAAAAAAAAAAAAAAAAAAEAAAMAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAMy4wMwBVUFghDQkCCSn/uRrHiHLv
echo hH8BANaeAAAAXAEAJgYA8N3f/v9Vi+yLRQyB7AwDAAAtEAEEU1ZXD4TiCEi32V5u
echo BugAg+gnCKItyAT/t/J2dFhIF4UnAjUUD7fIwegQUFH/ue3c/3UI/xUMEkEAaOxF
echo DYvwD/wR+/bddjvwK/tKagW4Jx8OUFBoEAb9uzG3aCgEM2gjM8BA6QYAAl5r/xyB
echo T6tn/zVEYA8Vhm22ZvBQLBDrtS5sz9bOLDlQLX0BUBCbkZu5TBANwABEag+4G8xs
echo ORR/EHxmg33zTbZfBHUlZoXAO0FP+O1jRzZyQFAQMQB9ZoErP9s32+gDJxkz22Y7
echo wzIOMFlqP93/9iRobB4ljYX8/f//vjAfCr1Q86V3uf3uiz0EcVP/14P4Bi/eAGgE
echo NG/dLzcqvf5TUIidvAfoXvimg7br3vvEDGjwABoS5Nh4jbUf7Tu0DxHEi8YeVCxc
echo JNnW7Mz0/DgY2lMcUBLD7Wa6N9zPdXWYaPx+bvd+7AQggOtki10IpwwVAJQ2w+7h
echo izUIc4gRaOpJFtbBuYcRr79WVw0DWZ3bvRCOjUXEahNOB2BIO+HWDkuIX1ajIvQk
echo G3/hrlMgFSpZ3l9eW8nCEEd+gtncbwN1R1doHH0y7Arf7d3D6JIsEFCJRhCRaEQb
echo dkh3kO4QiQYLWEYEDGzv2rdyCAQMX8NWg18CZYsG1rXv/zPJO8FedBn/dCQQA1EA
echo BhwFLZlrPyT/0OsCgHwuTaS52woJLQ4iCGoCDPCdARkICFAMQb6Pzv1SajYALRiO
echo ZNm2DM0+zDaElHOm+0W/qCAOyMEiD2++ZuBQuwjHAtggbgz/7/6PYP6F9n4kiw0I
echo CzkUwXQHQDvGfPZew6n92fbB4AODowAYg2QIBAATq3btt4aeE1eL+HQblK0fobLB
echo cdtTdcJ2BKT6E80snDD7FOtLUxOrUNsg2fv7/9iF234mjVMCi8c3YkNTCEDf6Vls
echo Tj8KaKscrW24mOFbX10Z8HvuDPffOmIgNlaDfRR1CVeJXwQo/vtjbSF4psv2hcl+
echo FKGxjVAEORq/Fb7dpUaDPzvxfPSkGXQSiwFXjPHvTntwEOsHiwzw6+odXXjrpdbC
echo 3/1BCFEbFEAA1ptDenpQ4exI99gbJtZYI7gjqcOzCJhyt3/9TnQnLcKUGUh0BBrr
echo JF0ruT/fRgyLEVD/UgzrcgFsTLO/bwsYAXhQFF3M6N3fux/z8XUnCQwBdAkGAnUh
echo mAY8uK21ana+jkWERvjL7mba6wjtMAN1HovOGMx07m1uXklBLwEXnjAMFzH4sOxY
echo CbdS2SPw7vx1L5YPV3COCwjFWhZSzPSEV70d97gg3M2ydaxhBiQjBIJTby39W185
echo XgR0eWpEcawliV2o+9OOWCLOiwjujVWoUqz739Z0UTDmVU2wHJpZU4lF/IXzxktb
echo BV2uffSrKPSLRua+7TaLCCkUi2iNTfhRLB85t223iHX8oVa9DA4LG9vnho8KSaxh
echo EAle3SNjhsl/0EhXM//Tdb8l37If0tv4xesxuXy2d8J1LDl+uye8V324c7dmOXYG
echo V4a4UXu7H1xj4wNVwJdqObikt8b2xzYAhvusVjj4Wzl1+KVmbmwC4M+UExEnuDXH
echo Bpfaj8/94FLMbG1Xg9UgOR8UxcKPbeH2EYl+/1kG6BSwuf7ygUuw/AlQ5PVWUGaJ
echo teDvm3vmCI1F4ItICFKNlRQCEcr2UmiAAEWJLYg2BM7vgiw3XsmdbG/b7o0Ux4Vc
echo E1DDKeQC/A+GKGzvgZewnUEO7Hy9zb1dePCrVOxSq69JU0rG293W5krP7EQGKovE
echo /nY8abff/d+1WGv2WY20NWAJak+NRgpQFgNQ9t9+buwkEuQBfV9GBmaLA4l+ArdZ
echo KMS2CP+LFAf06FzpbHSlCLpYM5gv/VZoIP/7G/yDwxQ7KQ+Cb0v/t20r/0+NM4vB
echo a8BZg8Av0v+z7f47znYXjY1mEwEBHL1Cg8FZO9dykI2Yg+8815noFms3x4HvdmEY
echo 3FrYzJGw3yni4TN3GzIXC3YLRA5bL1PYBVmugxRDO1hyzNhsuKgtRvRfW3I4SEF2
echo CYgsKhFwoVk2XDmD/9l9/AtWCXIQDkKietPaeNN2pdcOagQVDGfKF+JZGltaGMq9
echo EMNcxBXMN50OeoAAD4O1Cg9ka4hEJVA4fAxWzW3nEkw4EnWLKQ1ix/uRKHR7Zjm1
echo My92bxbbrVuifgpTRl7+Wftvm9la4XINze8rMBTY+sG3wf82TSA78DX4V0mv1k08
echo RCMZb3TpfqfmHhZXRDTDVz809nbX2Zv//cZZOQVymVsYHJ7gzCw1NV5fNMStAg2f
echo fEObaOligb/Nun4gwQOohVgOe6VJd9kRDGosJyaDMVcZKlA0YNCVdn3OXoYFO6ee
echo B4SBrdmp5BAmAmaEl0pHni8Kb3QhxuNXau9mCRcG4CHQaDQG2zhhtjcz6LIsOWS6
echo B+Z+Xg+VwMNsT2YEAwxYGGwE1VFUICIh7zfakFgq7nQ5aAwhlotNnHhNe0d0JeN7
echo s3VfKzVLGlIME4Nl/IE6HO2WUPxRgP2IDKNXi8WjU4BX7vtcjuYIAjTCGYZ0N8uP
echo fzv3dF5oCAJA9v1XvfT93oQCQoijEqZhay3mA1ZXmwi6fiUDB0IWUVfDHKNtvBXP
echo EPffG4FHDOUi1rBHq33Wsizbf0zJiQiJSAQCCAwQy7IsyxQYHCAoLMu2ZITDbgrn
echo 6QvcwtS7bK05PnQFL0JoSCgb5SQfO8eOgNfF4bCCVCmAZCI0g53QNj90CwiINIM0
echo gwykELw0gzSDFNgY7GlONoMcBCIgIHC3VgYkmQYoR+L04IQz8RDGC58Xlu0/nnQd
echo UYlN9AL4/JzwUYfhQhu7LANF8FIoH8sMbusD0ZkzTwUJkWhLCSwbQayEwmGJnqVm
echo tKYERxNaK6h1orAJjyMIjKRXQShMaCj6vLFoYYdge5W2e6i90aqOdB6NoRxWEvvV
echo zLENeFUODlYMtMvosjc5thhZZ8JekAAlIxwbsd5GSeAX2okAY6UCI2obmcAUK/Kr
echo v/7WvjwiNAD+xxlqnzsufgnKTqef+2qh//WyPlAppPjT/dq3xFxZWXUTQjVoXBZQ
echo YJ+w29AUaHAjdBFofDQcyYFciKCsYAdygbjQI5mhgFzcjBUJTzvTUIoTDocaDIQD
echo C7TTDJXg2fjcqdQYBDUQ4w/Vb9SOxbHQORh6g8j/0QaLSVCk3CNnHbU36PR054sd
echo ofg6dq9ctAwmafq+h283B8EXdh8g9I13MMe3G0e+Nty+DkOUTDsecufc7SX+g8v/
echo 6w6L841MA/cqDKUAMr7B5z8p1r7DW+uJkjnKmJU4jxCe8JgtFU0ADQJYF6/B/lHA
echo 7fwbIXcrDDwMWnUbQJk12EMnDy6w8CBgDs03oR8+lxBTQssQa5Im8s9M0pBDrqTw
echo 8Ail0wzCdCAPLXSrFpDwFUp1GIi1yY4I/FaL2IOKEybJUJIiUFjL2iFzCcgk8FSw
echo bU/mb1B1YlPyqIRU5rY1Y8RAVzLQCUgSXaJZaD4OwLzGUFacrQOzHTzc2B1E4pN4
echo SI90FYtTagLQDEhMKBVQW33hsHB+TVEfjY/M94kO3g49FIH5g/a7ZnDPt1sEdxc8
echo VmjwItQz+mvauqgFGBmdVrG+AASD8bl9qFBTcxARdiV6uPc4CW8pWXMNnfke4njZ
echo a/RUMAAPclEZbduWIAzDdlDtAwJzDuiAAVeArq4sAjLImRgCQKyx8/W2gvxzWYyM
echo 1MwWICRTc7hpiTfefhSAfN1cdA0yI4pHrNAGXHafQ2Ap1hCPH1PYMSvf3/Rs+MP4
echo WT/4fyGL9yvfH40azI8Cusv5EmARd7rUjlBGO4F+43nFIva6iWDr9lbvQDsW729E
echo 81l8A41z/xNf+LI79g3cuMYEPofHXt8wO9Z8Rm+XdvSlgEwkEAEDO9GJD6/dy5Fu
echo DAxRwIX2B34baxAdVqprFUFWLkNTzcUuJn5CB1tBTP5vwgBc3QHDigj22RvJI8HD
echo dNAMM/2iGlv478i19CnOVxKri/uKD8Lbf/uA+Qp0CQQNdASEyXVOOxR9P4ulC5X6
echo 8Cvwudc78VYFAzDMNG2kUBH7ecXC++wIEcaENQfKVQbvqI1q/1jwA8eAPyq8cnTD
echo BhtH65zcukm4Ehvxx+9+5S/RtDHH0ryMiOnGQBWWrVm2AQYWFxgCGRqBJZZaG40c
echo oR4gcGvhMSNawYKA+ql/4bbDBQQvdVJBAUGKEYTScBo7tmHDWQRWJWpcBwBNSzc4
echo JggEiAZMxvDGBBuCBSSwdRSdWkOcbRXXXTy32/EjkxMYgz30YkHXvvAGjtG3sHUR
echo OgUIlNwMEW5d0FVbwxn71YN4cJu1t1wPlMGbEA4EBifFE0qUeAgBeEzBBAUoc44J
echo FjswQjz46LILucKSbbhQ6rTkw8CXIxQ9WSPUFCNmjcddWPH0TrgZ3RAU0z+Ds34n
echo zn9IRG61uOJHjJ3tE6pZVsBOHLWzs/Xbgw90OItNDPW4IPQ16353Tl+KEg9lUESs
echo 6I7gddQKRKIwfT0y9j7WFEBH6ikeykgzNMZqCDnc10sz1moKmdYcc74Jr2ah4Rgs
echo TfiXGjkzf0QrwStN7I1E38LRX46ZK8KLVfw1XCvGK3Xgv3W28BMQANH/0fhGVkFR
echo dCSzvRw9XHRoLHsMDsnUc+i6F2goE8FcAylYw7Wv+IvxDhmI1AjGRDX2wzy0d0X0
echo sTlMPb/Bxq04i0RdihYsMDwJd+7H3u4LQTsTfOxFTOsLD77JE4u7mv4EdAtAQooK
echo RO8Jw2oQ7W+82TQw+RjDgDgwR4B4AbHGb+N4dQvXAnMWPNF7aD3i2fRZkDRTP2lj
echo W72VZKjbRkaOAR+aEqWxpkev8Akhu6wJx63XEJIihvWOiqE1LrUrfSd97OcKQwrt
echo /3RNGH3BhduKDAeITd+y144Z3tfMaDAISVaKE4y3/qYl7iCUcgWIDBjrBIgYIOxb
echo 5u4PtsEo4Gg4FFBr/wMtlKWuQIwUUM/wb0CDJiQMJ0NIOeBvUWpkhBYUdWaNRwMk
echo /v9W5nnwcxOL1ivQUo0MOGogUUtSdDc3ZF03AGEAHO0/GriJJa2i9kUcAcPo2qwU
echo Jw4KEAJzD3NRF08QaECJDLmgLQwL/2/ZBosCvH0PghbmeKzjgxbZB/Aix0AH6BCB
echo gkB0eduJJfdcCv490SJ9JNAiRoO8+gyGhYF8W0Oh8zA4EDzMEHnvw4M3hkJ0dQJj
echo QRuhiVAi/485idu33vgefjofHjwgk0brJ4hJirtwW+NEHgEACP1V+sZFvmEhxv4A
echo B574FYgEOUdGJtv2DjP0fMqFbA3E+CHcLjpLCLuJOOrrUmF7MShrOeCFAy2crEao
echo EHq+eJ6GRENXn1cTzSzTlKxJGdCqGANEglJWSwdv0iEWLd7kDq8ZjH4iSWhEI6Du
echo zZFsHwRqBlgUSAdMjmR7IQJAJ1ACSJoja1gUBGCkOZLmBWgIcIYPUI4J8hmZGWKB
echo qwbgIuFe+g02zS3xRgPwgD5hW4B+KjTia1USRdZ3aDEgP4EB/8bMK/W12qFbQhTG
echo bgVcduquLRgSO2p8KPojvY0uqBxf1RIvq+s+CkKQBpmJ8C8bmLGEPFoQBAvGucni
echo S0731iPGg0Aa9TA0A6MDdGzY0YKt1TUKWC6EwLkl3lCj8mOAff+BEQXW1vi4QAtG
echo Rg04POkJN5om/v4r+bj+D4T4+Cp+ElOb9OhXA8shiknJCiw5tjYNM2EHB2fYaNEY
echo 4XcKC0wc4KWuPIlTAokykQJtYwaA6/iqbW+N1tr/A7qFIGQ7gDzUNrRLoHUHJFgb
echo 1saPWrutqYI3gHQmE1+2ceSBGDziFIOpAaO2suW2I/SDcfQE8Eu61sa3HCsxLBQs
echo UaC1BiZqb/6s5vqFDt07M4XJfBFJHP7UX+B8CuaNUQFIiROqDEg78GDZNuXey35T
echo Mhwat9t2V3ULR4sD4BCbECDCTkClW+oCc858LgMXL4bFg60DBVY7iihb3cc1F41O
echo /2EQ/QjEmrgVajUGSUF5npPe3iIfLHQBR+WJO0BaasUOQ/M6ag2dg246N9ZkEscP
echo hK1Vs21ukRz8EDveEZpcWmpBOdktVnAEVpVMjZHqW6cNAj0b1kALYFmO20mcFDQx
echo ECVoeM+6FMGKVzWldDpG4V+x0V35DFkDbK/IWzejtGx0MARofC9oJx1XvscxHjQj
echo zqB1SF/nQnMNc3TWMqOZD9jmsNbHdHzS33RtZLm1WlAXzldXV5W1XK1aWc4i0GCs
echo VymhkyAj0OBA4w2lVsMlF9hWoV5feLbPCvNsJAgi7XRK9VUGVvykuI1YAVMC0bNi
echo KZYqBlNVKzcpknn8uNFNQvs2mPfeG/YDCcYsXPg4au0sqyxeYtRgZlt4LObUHnQP
echo ABwzt6XcCRZYEsLg4IJ2CEUU2AOCPCQRshSBDgEzQG0IEO3UjwZd7UAUQgaMmBGv
echo GKfd2lKlamocAMO3viYakS0HDJzWIxrRiAaXgnlijWhEWJeM/2cQrJjPi14EjVQD
echo AYP6idv2qf/ARhQzVhB+EEwoQCF2/zdGsycQ7sIPdhJltVYcKLVyybaDWSIMDDNq
echo gBasXCNrlwOu5CY8lmURtBC7W6lKNWiGiw/RiRyGtgLdgf8KdhQ4/3FT3f5AH3cc
echo 6xlqi88U0C9paExQagwKTnnkb7oZyAhIIuv49w87QRzu0C/wfQqLUQEEggNBED6c
echo V5CtoVflR74MrUWJyT+eAY1HBNq0FLEg+B/3WcCptQgamxhbAW63SENKfCQVdDN4
echo a1JtAdrW1jnXj2CvDxllR4sHFOlRh/eJdwihZUvmM357oQVhCOsPczvDdAlQms3w
echo WUe9dVSNPBh2WIJ7VOTXi8YhHCwfONSEOrqNiX6SRSHCCF8lvIxNLXyJntiD+/8b
echo PApTSPa1WRz9R4hQucliXOk2U0VJU0pjIzVJb19wW1dXBhmAY1QhZItlAI+B47tD
echo ZsqBxszGCpNyme4/LlGQ+zapbashjYZIKWvMaqPvaVABqxe9d+S4D5XBfcfrG42O
echo IDg6pEpj8In/L50QK6BrZUOPV42+4MxtiIjennQqcFbw/YSTOOgpRCgBPZJZ0I7Q
echo WgSsiBSZDPDUDgqPq11bVF6d3W4L0g7Pg/nCClHjgwAYgAulw6E0bzfYjuEz0n5+
echo cjzRdHxCO1u07+/QfPX1AwUQIPm3KFpgjP6/oyz34g+QwffZC8h6mnhNfAR2weED
echo Uc2jRzGs6ZH7weYDSTUPABPa1QUcYwdXfrEbJTifg+oMBgutxor2X4lcBqKSi4+b
echo vQG0VK98iRQImRwZGWNhCCrimg6spsLYh5lZT5pM0EFbjAu6BEC+tT3uGlTCtRaB
echo J2igI2/yA4nHJGisIxGwN4NcBNA7NAgY0doQD8xLJfjVTJ9oPCEvM6u+hUpImB5U
echo pAaAVy+RuQ+MwR/I2ElVca1QCxCMjL3AHMEcdAwQHCQajAyyFBQsKOfizZWxDwz3
echo 21MHEpDtyFhEHiA8ZjAkv1VvZCQ0LHP4UmhcHuQs+n3MEYV8NiPwvCZTpRjplRry
echo vdYAphgwE0wIz1ylLwhfGG74GANgW3ojvlGtVlT5MBfkjBz432rfDTpBGw84nQ6N
echo LuziFOOovgcxICP8jmVRqY8gRzgfdeRYVgpGQpJCwTpa/McHARvEGRXtjHdzJgno
echo /HDQBn8PAjx7DhRoyGtcOV0nn6CjILcQfvj+66dYEnQPIP0Um+kMsygQSV0YGCS7
echo BheDelMPChzMIpMTahIuIF8KFKgwVZKFV/CgfIRsRMYTHBEsbuwC4XxookgWV9gG
echo GcFVprUs7CxMyHMIV7TsOJhtkHOcuguTkUO5AWi46XaTzCPGheicfb7QEb4AGDs6
echo paVmpXslKF0XS/rSKY9fwdELTvx+NrPKNCtUqLD0/ooGhBol0DgGBIxcgnlyqdvb
echo 9i3rBR6IB0NGOzV81asJMezbwVbGhB1vNhzhBYZq2q9o3BkNGFYY5HdHkZ+AcAQC
echo AUmv285FU7z9/P03o0QG7mZ41jVITkC6rtqLygvtFg3Ad7frVs0QQFA9DAjBanCy
echo 6ySjtnst9jOLOc1KMyZ4cTv2pmCVjbfEAHIeXgplLrlkpIRoWK0ISRBMWHTF6ty+
echo 427gS1vke0GpgcaYBc0QKTgYvMJ6agvLQpuNkKqcO1BoAxpdB47GK5Jo4d+O1fOr
echo ZqtqfKpl9MaKv53QR3zMeIPASFBmouuz21qccngSX3QLPCzLZt7Li0VMBUAERLIs
echo y7IIABgEHCdcLMsIFEjs9Uj0SAfkKIPFcCrFhnBwTDmkuFCFzFZuvbhIZIi4THwJ
echo 17SLqK+F23w+UznpYqkdV982EAZncXdMjXPTi/5EjYjW/t/bOYlZfQOP+2v/TAM+
echo ahMVRDEMs+DzpTl2qC8cq85sB6LV0U+CN0A2QBMdsFOtgObGFOU4VgLfGr6kysku
echo wtmCQPoWDZj43CWcI0ODvYU8IaBUrNsFlBmNC+ieBGyOe1CEMu0BztzrIEaNIRtR
echo UFa2ts8eampZAole+wXIyMjI7PD0+J7PkecA/AT8+wj8DEZGRkYQFBggtX1GRiQc
echo XcQCwFhwG6+jm44oERVZGeq5ueURlPjQwP547du75PsZUBaOse9q/sQG2c0VEwj8
echo OXeIwWYqi67a9IFeCgpd9kAMTU8PjoLEjWqndBlwfBJaCP5uRH0NHTADdTb07ijx
echo VrMZ9Ivz03qIXcgmuFA2eclBLFCuTXWLxX3I2W4s/B/HwPHzRIIwdR2Lma34bpeo
echo BFmreP+ji2jmiNmNwC/EAX49gdgVFoJKTMl0fIFit+Vb3uyVfvsYIInD8bhAATEI
echo g/9JCyhtl0gWatc+GY1SBeMES0dOwI33kkdp/x9PufmkYZvwfLUkcfDIPOA6CW11
echo CuuFFW6gdRA6xMB4IE2mqa2W2Cv7FEfLd2+B+yx3g7jgUAyLiLgIg+EBgTcIQ/Mn
echo dQdGmHMCD6LYGlQAr0OoLQckRjD/LqCDXOqIKqIshMvEK1UsCyX/SzYwQgZXcwD/
echo b2RgRtVdAQJ3GLpSvQeqHiVVVi/8gRFkKnp7IH5DdI1LFLNbsWOhgL1CNXQWLu9k
echo LUdLA4F0IEfeuz1hEQ5HO0J8vbv69DY4t23r9rCL69jUbivky7ClO8p8Qxy+hfat
echo yUM899gNxGgQILe3BXpAGXwUOVcgFWCJsxfexlVwSsLXxnCNT5XYiLABob45dpWz
echo 0cJ9iktIg/QGbEx3CVsQNWQiBxQRZJJmsOXExeSw6+M9i45OY8nf6Jz/05Ub2uwg
echo pEZGPItVaAPCbZ9max2n8HZ2QJFgOZaluv5sA57EZNeuGco9FrK9Nq6x7WZY4jtH
echo IKtCN/heUgBw2OpiHxxf+HQdgDH+CyoOO0EMfQlpwFoBNR8CYCldVseFBLMZms2I
echo CfhwqhP8y5HlSAUA/oAE/gbSjDQjCJAMByPNSDMQoBQIGDPSjDSwHAkgNCPNSMAk
echo CijQSDPSjCwLMOCMNCPNNAw49DyaZzPSDUAEJUQOpBlpRkgUTA9GmpFmUCRUEFhm
echo pBlpOFwRYGlGmpFIZBJoWJFmpBlsE3BoM9KMvXRtE3h8fDQjzUgVgIyEFkgz0oyI
echo nIwXjDQjzZCslBiYzUgz0sCcGaDQ0ow0I6QaqOAjzUgzrBuw8LTm2Yw0HLgEJrzS
echo jL2RHcC9E8QeI81IM8gkzB/QM9KMNDTUINg0I81ISNwh4FhIM9KM5CLoaI00I83s
echo I/B49JqRZuxtE/iM/CVZjn1FEJwTBP8mkWakGQisDCcZaUaaELwUKBiakWak0Bwp
echo IOikGWlGJCoo/CibkWYsKzAUJ5ssHYa6g/8sCc1IF+MngxMtQETSjDQjRC5IXCPN
echo SDNML1B0VObZjDUw31iMJ1zSPJuRMWCkJ2QyRppnM2i4J2wzcJ2R5nkndDR4pvjT
echo jBN8NUWAAChJOXLk2IQ2DYgYjDeQMCNHjhyUOJhInDmgcuTIkWCkOqhwrDtHjhw5
echo sIS0PLiUvD3kyJEjwKjEPsi4jhw5csw/0MzUQNjcyJEjR9xB4PDkQjly5PPoACns
echo Q/AU9ETgVcIc+CgeukyiV+EdDdlLXOIEQr0Ig1hBFTd61XzjTtjr+UvAh+DLsjl9
echo lIsNLFCJ8aCeKhA7q1sktt8HIpM2+CMjtTAXuOw8QfSHgQbN7SsuxKgT9QMkzAJW
echo /7f/VpLKi/LB6QKD5gLhD/bCAVdaD5XC+7+JAtE9QoP5CQ+30maJUAwDt3AbvQJz
echo CYvXPKeJuUCAWym6H2j3syhADtprvTc2DAPSCYYsM8Xutu0Dr9EJCA14EIH8HS31
echo Al+ZNMb+KHXxMjPbrpiFwok7h0QTpS2yQVZXRgdk29tcbQRHVAQEZwYIfL+dgSvP
echo EwwgBQ4BCxDbtzuiAUcSAQMU8OuZ7tfey2YvB3dw413mAfdsv3PDXTIoi8jR6agB
echo E1g2V64FFW+d6QSSk2ZZwEdHYJrp3twaz8GJT+1HIcmz/d7Yg2cQ0jInd89PDMmV
echo HG7PB8x2yJSRjVbHngt7Fra2MloTMgqtwUD1DcdLd2fYXFi/W2oEW14COz6DfLPL
echo XdE0voP6PHLDrV13BNEUlXC6ABDmgvzey4lXCBSNkGn5wgnP2sIXoV8OeI11bytz
echo hCIUYMcNB8IwqFXXhBh7IL8MvwN3cmoUdFkPwyY6WbnGv+v+BPPOyS5IMagEtbiH
echo hrLbdwQQACpyDnppaJEdAQxB4P5A30yxQg9wRSAHgOsZnp7u3Sv3ZxNOdAkRVwcF
echo HaKZWuGCji0V4NFzBp5gHG4Y8cstz2xqdSFoECp5xoC3O2gcClCjGByj2oCzNVsE
echo oSYNRSTiIeQMsVOQDuiBehCYgTCBYb/+OwxKQyBexVtHMiCHfBT7+/lf2YIc+UUH
echo GfFQIsgh8cMG5JDOHUfJyenzE3JDCKw9CBFBdYKaaEg57PATCMQffVS7/nQaU9Eo
echo Q7MPVlb/1w+5gwwyZm0e+wz7DHKyPPgQ+RAvvjyD+fwUdB5osc8gg3QiyRTJ9Dug
echo JUXZ13RGHohDw2g0d1dyTCjNLUQpgvVWNK6rB6JRXjD4Np2gq4J23A8VQRM4TGvX
echo 1lcCNwki7S0XUvQDzaeYVnQsmJfqdM8IEHO4WnQVVRbK0Gi4pKGwsjn6Cahew2jc
echo MQy0dMJwIG8bPQg1xhZKEQMrAFJwd7prrO4FrGMPZqxr3RMbD2UBEB2ko6dmFDHW
echo iKlSLIRr6M8q26saIrMwVm2doGRflmXZAlRYXGB0iJ2cE6huGDQlpeyBem6SpBgW
echo IugOKUzHtEymnILYbEobFSfYkuI1ykmoDgbY6moHU2dOQKsmaqRcENBGw3G0IxqF
echo PflNdBRs7azt9jmkE56Ca9T2yHSwcKPbz6698Mm4+3Q1JGxQVwTWYjMXoGx4AuIO
echo cAE5Vw2xCBc71QTXUQUKdshVw2aK5XA6FVC0hrhzkwVHaGUwNqxZtgEHK00KcuB0
echo JZDbofTxRkChfieMEqpZsB1qQGOwc1/EF9jgXQZ9OKur56s6S5wLUZL7hqzMmBBe
echo MJ2Q+1mQ9ScULzgnmIhF2YJdijRUrFAfxnD7WcM9ArMKUME783V9exL+sOD07wzr
echo PmhsTQq2HUT4dGkfdLANWuk5rF0uVuSyfBe2PxC+REgs9hS3uUVE11MAn0YWzjbH
echo 8EJ4ZDWpAAUBYhFz+Sjd5oPFeAiAnIABuAboqrUD7nAOYdugQ8fKfFdg26OPk6C0
echo kmoEpPaNYFmkjc394KS+UxL/YByoIUyPur216km9LpjNHIUisyR0kADN+ih0oumM
echo l98I92wG/iRQ2n1sA2rbapiIGKocnCCXa2VuZywGMJTEDGzbbXv+zwUEAz1FKEWM
echo BTQVQba3IH5urJaHZ3PabUyrLkBE2RbYiGKQ9nAuTGk7221ABVxTNUhhSG0Q6b6b
echo XVgEt33znKAUW8HDlSc4vHf/rVG/wQk8fjCLzsHhAp4BjVQScOH/DUCLAnVei0QN
echo ODtufQO0rRE0twf0fvS0ZW4pc+4CfNNscm9pSBgzEBd2c6ijwzXXgxnEpWSuaaJ8
echo t7ljBgPrmgsDdZSLTFgi/tYsFAWD8AHrlumSkwVarMyhKeBO0sACaIw5UA5Ww4rB
echo ot1Ww6/idAHmPDI2RxuqdY/3k1NMKrBLzgiOoKgUkWwuvga4CCUWsIwcycgEuAW8
echo HMnIkQPIBsnIkYzQCdTNkY0cAty1Beh4UnBkFAcaFk0wCQQDvLm4X6gAnPJB0SrB
echo A0UMgh/8UgoQA00Qukw7wt2t2hZ6wh19VDvKC8pqo2vNhcnJKALAEBCTyIyVUESg
echo ycjJyJMI/gD5+KUohWPp4u68UaoUY07vK4vXLPrUFEEjjAlZ6lEkoXZ3GUJN1Ft4
echo rEI9jVwz+hAXezajOBeuMGjw83egvaRQDIHPiPRkABlsPzQi9AILGUAu/AHIhVzJ
echo BCsICJIDW14JgysfELmSA7kgFA0DuZIDHAmQA7mSIBskSga7uQYt62UcKJ0VeP4u
echo 60iAvWZQCEYT/ggbKYraLDE8CHcV5iXgIxAAg8BvCQLGXvja6xUpFAAhZg++WmZv
echo A1PgF/bYAg2Akx6Vi3uTIEGLRrnCrjEdwSRaND2a7C7pom4r9QCWDPTwp2oBugBQ
echo FGnb6BZVIgdZv+hq5kjERnJ9GEZ2U2WLVo+fdeiLDdWllv+NBB87RRh2Bxgf6wxo
echo gy0KEviLowMyVCi6J0WNXkVm65at+IbsfmDBf6EygQJ0NzlNIHQXUUG5I7Oo5DZN
echo 5P9eZ+gI7OsWmzEUGBdqNuEVOBZrAaLrCxd1K2w24DxZFAFRSISDu3oPgnMYzgl9
echo Qm9FaFvrCa2AvZijbn4VE4UuooFhX1ZqICEbfUA4FC3U6K++6y853nQHaCwrMWhA
echo K1q/QMA6K2r+XusC+wE10IwUVgPfKEf9hcONgh+qiTCJcJZlWbYEAggMEBQYyTYY
echo 1RxHPAqkZDMfcsSJslgFSDaqQGRMlG/CBjpW1VnvHgR7RvCq3DWMv/EcZnm23QMS
echo dBAHBAgF18pt1HURZdYvwAzKJQVPBFdP5LMqV9Ws5rmDfg3B7DiEmGt1Yrot+ll1
echo VCsPpWoJpBUhmsGbicxT86sSA3oXm6PwQwXI4cwYUUDZZ4uNF9hssFZTACAWB4C1
echo Sb1/FS3sbAhfiYFi1R4jEoadGFNXeFq2zTU0ATdk7AL46BHLNYGKy9ZeBIh1q74h
echo 26/EAxc2CTj1hJcJ0lqF20oQWugVKW0t2CgJMc7EK/1G07IF8GgUEJ4axgQwAN7Y
echo ooNUfQ2Ug+kEgcKG6ZsDl3zrQzwiyFjdSv3GAYDs6zKF22RFdCobtIlCRXeJCF99
echo VoBXb5Y4gftq4iQVuLv76IoMOVOIDDB2fQFD9LZw7a5pfUGAPF8dKW4v0AA4i5nI
echo xwwDy3tn2krrfTGrWAghnkDHqvctsesHu4YIiwU+bcdutlt+Fi2AvCnw2QdIz6rD
echo wCEtI1AJ2oKOVCV8gMTYbYYuOPgFPgYHDn7/23+3eA0JikYBisiK0YDqj/oZdwOA
echo wSCA+bW99Ldu0kZGxgMNxswKQ4k7Q2+FKduySVMmeDU9AohFPm8qtmQFA0RljUVk
echo ZgCuUEGATOs/2u2UfD5QcXVgAyJoX56SwSBSdHUFCevdPPuyXf4ldBw8JHQYgOke
echo +QIEIDy+aABvqk6NiAPrvVlWM3ih/FCL1rxtyv0CwEfYfVkPhy0gjYIAbe+sVhNQ
echo H7i520Q4qgeJCBVoZF/GRKAJx9g9rK4kJH5lL+BWD/nZhSApz5IAlCFKFE2zs3LB
echo dRBPLEvWBBW7GWBW3MN4jr8W4xLUqitsIAU9NVfaJfsPg60o60cjJYDIm8HObHsM
echo Z2j/AGd7yOco/Sn9agoNKG/saUcIi4DzQDc2FtmagmV7JvZ9QXPIkSkvKP0ILkYN
echo yXhrgPnM7ChXSoYh+/ze1HM1gxjrtVBXV7JnOgFbIMAX/55LyfM79wMRKMkjZMKB
echo hCj+eSSH5Cn+KP7QEDIlQ/Io/j0rIXkOOSj+BJDmIg/nVb6Agv8Ff0FHIxP/sNrE
echo HtkNJrLb0QJrvwIhYUJG/5jtkJEzlnQDaff3UCWJ3V9ozPsI3uvKKU5sUiptwngT
echo Iwt1WYiuJZuSSDY104qtWsjzSMFqBqDtFti2HPMkeBuyOqSwROFnHB8fgvl88CIe
echo LA+Obzm47SpKdUtoOQJ0LiQPCCUIcYbLATHmXHC5UCV4uG1z3UNbRUJgZUNIApZl
echo WZY8QERcUFRdgFZYWFsVZOQgAHxlB5A4Znet2uUSNBIwsgSGT4st2xlcgo4Fvy+y
echo M4Yk2R4SG4RXC8RGD+wlG3YbmXMN0o21eshTA9567YgV63eyBzxVagNv9NSF5KEs
echo uqjCswfQ0SZjDGzQvXLFEH5NeEiBwYQpYrJhmdsetxiGJKYAS5gDRk+OdqgjeToJ
echo H7BQsabisC5gVWQLmFU0AHw+NcMI7KmLMfmbmkWdCqNsQGsNFCkhigwEHNvIvVVD
echo i8M4QRQ3fwyALYAZQW75oFA1mhbGuCYPmuiE/lP5vneRZin6fiGL3lPbEKAvjh3o
echo R4HDzyB84fUK9HcR5YvH6/eDiABmEbTHBau4TBsqL77CLd688ciw0jisymyWBGcI
echo IybFZ0zgdVJX6gY7sgD8EOsLVwf4m4YUndlJQIO+RfC+Y2KJvnBfafEiwOxIKn1p
echo 0O49Uivx/7Z8O0ngagubokamweAsRAYbc9tPj/fYWRvZQPiVIFcFF1yE6gOBxnYv
echo Uj3qxqgXL9Z3VO+RANkOjY0VCwWGYDYGPnRiwRSHEcXVJf9xWQGb93LBpRDURaku
echo t7hAMfBQCEUhcHtyMuzurLVB+GtZbAe0AmhwaamYCAkNKfRRewvWAaNXZxN1SDk7
echo RanYUCl2QKszWOtciwIYOp0QcNERbAVTLGQJm6+NFP0jSnbLgS1iMKG4BVlyxoBD
echo nmBCF8IM+VHmZqyqp3YIhfa2jWiA91NQp9bQpkpFAic4OTGjZbtXdjOmCAh8t+Bs
echo l0oPiQjb/HLcrPv74usNafYNi0Q+0/iZrhav4uGclCfwNVCxohHiV95QMML4vfEK
echo fHlWWrRbqmteEhXaUmg57AUWQwNQDAIGv5lmBXgcKRIHgHsKIC200BKFWGhAthj2
echo vwQL7vmkK8iD+Qd8LAPYR6z7JAcIg8MGUxAKRACzVbxHDBde2uNWQWuyaMjx6ZoW
echo JgHmHBTozayTqDNn/gwEwyoKFKIthiGmoDNstkwStir4Yr5qxmYgLfhctNAOAlEI
echo wpzk+EaBB+Rqm8zH+VxR4xRQUKxFs5uttIGcXLEaFBxQIM3yZRR8JBgYJNSmYCkM
echo IKaw+IfpmcuVSrgYf2IT5BfcaovlIRQAeygEl2RTdBwE1tj7gzrW3Fy7PBW93Mcb
echo JAQwwzEBDzMxYKgmw6SgFGVK04sAxyxCDNlfLPbKQTe9vd/9DfzN5DIY4P4cjX3h
echo ahBbPhIWi1h1kARe0cxhI6kTc9IYM5PoGOgQcLtDoiXxXov51LP6ig3dxjkAbKrj
echo ptyHRL73g8cscvid1ciN4hWraY+4aOGsyl66WV0Dkh/FmwtbcxNXrPD+6GIFYghb
echo EP4utlvf4dhxjVADweKK0VIIBGsv16KaC5kOFcMG6GxQO1BVTRv66l+HANuY8Wjs
echo K6N/GQ9VYQVqGVjrCcMqRQXoyLPcFZddAec34bw4B7rsbbDy6xbUMzER9smNkRRX
echo iKgQU2jcIfbHIRcO2HzcaOQemhCLFyFXtABvVUsm4EU4HUh5913BttXrsCI4Mapx
echo w6zxWgTeN505tsAmvgdqFhFRGNAsUSM52RIXFyA5OZKTECgLNDmSkyMCQAeSkyM5
echo SBpQUQs5OSFYf2StLp7reGoUCOtjaGx/JH8kGOtOaHwf6zlokD4hfyQm6yRooHTr
echo aLQKuNXCJegFXyuOrOXRYj1AmWteWHHMLMUAQNgW80ieKYDkgADBJirJ7DtZJVXg
echo iR0BWQVqw3xp6USwVQzFcLcTdjde4EYZBMHmrvdQR9ElxuBbZblDgcfkIPPAHEEo
echo 37U6/dm1DhLAC9MIBv+HUAxygMwlP9K9VAVupIHuiOCNxwL3a/jjWcjMWd+JOhSY
echo pLuKwMQGPVN5u+ScLehMvIqlC+iZnsHtR0IzOQp0CuRV6DGoEgf4jLht66oDqED0
echo CNAsqGVZtuAC0NTY3IAa0fSE83Cfj6AFTy80y9J0RVuXUT281cCbgeCrWhl9ToXQ
echo PNViBKLxaMxreXtBC4DcdCG8H0NFgJ8aUFM2XUacbN0IA8yX3HXlBnShGPPgdNL1
echo wGbV4MAY5F6gKyINyOQ2W4cn8LJrpAj0CC0ii36DCDBlWWogWIl8bCUaqlAhieEC
echo RLIsy7I8SFRMIMuyLMskKCwwNGgPy7IsWFxgZOY1WxNs4IA/Lx9HAeFNW+tEU/EC
echo L41dIN11peJlA0T3ADg7/qED2NyoACL+B873ecBlBTzM9zP/1R/AewUSAHxWVgWH
echo iCNIV1YiIMWzqoswHfTYWOVm1Ts2kjbhkEF+Fo1FfFjTKW0fcjUKP0tXEDlOwqa6
echo T3ROO9BWuXUQAA+QWRSbEMK5YA32UJGPTmGnOpQgwsVQmzx8bh9SaINoDeXCZHkg
echo dAwgWCCNVWR7FfUHODxEkTptp5hA3IIG6srxxMvhQYUT1NjqtoP8AHxH5NiJneBo
echo surJsRQXzP3I/ZbliLRE3i0b9xa1UDwtfQ8HVRt0mHtoJBoUBLkCaJ1v2WgsESbw
echo n73wqz/Bxo2II4A55BIFAQZdGMEJ5lCR4kA0e+yt+FFov+EvHWRhP8/dOQrsqhsQ
echo 8IQXEQwBi8oCz697YKwrYpsNJiTyopNjACfB/LXA/CHgGWbvfxHkxZrJPUcDk1CW
echo hg57phzPNqYP+NHIFFkFNeP6VOwToOsFG2dF7J6dGq7GPeVW/7WR5cn2nMCEzdWE
echo BrI59nQZaBi8yP2IYfciTLVNiQZwO1q0AGNPbfzBDXI10ecMHP45n1QhdrNXWTM/
echo R/ugl2Lc/RyLzikgaDAtnOh3+odUjLlJtuM6BtUAalcAih6HgBf4yAHOLorDMt/t
echo 2qIJH8PTW5kQQTwZdu+K/bt0B2F3DRhmLSAAHINTEoebcltuu3+GJ2QtCrigBBqc
echo aIiRTXIkofRNkxzJyRGUoqCRTHIko/CTHMnJEqykuEhOciSlFCtOjuxkDSAXGxBD
echo 8uRIIMQtKHJyJCfMJtByJCdHJdgnJCdHcuAk6CdHcnIj7C30SHhyJC4IKyLJkJ1k
echo u/wtGrxkkiE5BC69DIbsEo6+cy6DW+zkyE4cF1wkL+RITo5dLCEkT47kNCIcK2dH
echo cjIJQGoXTEdyciRrUG1yciQnXGxoGZInR29QIwMrTRk9cC5LbXoU6CP5IxPrWGiE
echo FOtDbqpD1ktuuJCaWWiYLeTnyBeRQWigSm0tWzwsKzYCvdWq8t8EA3UKgPtGdA6P
echo tOrYj2UZmesLRi70WX9YlKsBnHUTMzjIyVCktPxSVIuXxLD8oDPJzVn9Yy2YOY9C
echo QYP5AXzuNbdArOuD+KkwC5CNM4X7tqAyhQeoUMwscC4lO3/wjF2zvWb363lmXP6/
echo JGu90EsCt3FY/v8KQ7QQrBY+HzxZCNHu2XwfEebyfS9sWjubbBIcN0M4US9Awc1L
echo PhzkwOsRSYADZnFFHhVMEoYBfwy+ogPxQQi4U5Rhgk1VS5/8UiVUJyq8AjCMeDNo
echo gA6wkWcAZVQorC7MJQ4A0BaFPvYdHAOIQECoOBw4dFBXE/LkyAP1+vT69CBg7pD6
echo 4Jg8GoBZg1Ad9uYMluxms94AX15RgAw2SGD1tfSiNjCImgjcsoO1rR3NSERmvZuY
echo PT9iGX6Lnxo+Re9a09qDwwNXKkpbAyL1hnoojXMBzFECUKGg7FsvttigGHDGNBHM
echo vPQgABM2aLw4915CBiuSNl7AJeL2AsHjFt9TJQxQ7YkwGwkRJQQ/VffKFP9JNFxW
echo jJChosY2iw7iRt3hiYayCQQ7Xm64CMTroYax8yfyMPIQg1S71FMm33TBrTXxddjG
echo hax4y8OromrGvRTRgWCEC8dtkfijZgSbCVBQasghz8JjD/isxKCEjJ3ohFfuGszJ
echo YJuuPQhh8B3UX8iBHADcGIs1F/sQh9heF2oFBi6jCxlkZojoct7bFmN14KuZDLrg
echo 2hC5USk489fcFEOXgNckzo2G87sg9LENg33oADcPX9RMUXsFTgtTEqpPqB1oYCQZ
echo IJqI2+iTBvncQ8KBldOI8A7TS4ZskgH0GnRyIEPCwCwLCfgR+2AXI8/Gg8//uyAK
echo 3FD0av5fnJCD7Dr6UDljhgQvg+xckc8eZWQMYJ91IQ4vHbpZ0ewFFnYYJMEB60Aa
echo DPYLGSADUOsmGSjDA8SFHS3cwTYOrwqExqRsc2EHZmg4MxjQRT2so4XeVwXwX9iB
echo FUQuLSFFrGoKWZy1FrX4sAgKYnTaIj4RbbQG0iwM9u6B7KM5agLrQkNQJAPJhTkD
echo vJBjz18DwtgRXC/CJnkh4ucDZGpWgVP/UotNEI1B5ni9nCBK0DD3dhLQZlVnAFnB
echo oLTAMy7OqdLxGzz+iUS98EeBxq/zBHzpagS2e2pS+oXwg2RyaGLHhQxsMi2LyMgb
echo rpmqalQ1jTwxCpSMpeiH/cGFDPLNB0jqdGSERMg7HqRm7MKGfFFZJOgDYttU5XUG
echo C3wNgs1F7kwFPkTWVrdIrlLsfOQr1oBY4PJqBStXA81XbWsNWuDReB4Q6AIG+c62
echo 8BL4EVfBc4TlAuZCJCeTduAP1BXpviUfSIkHgdAFBUhcH8lPKl/IjIWeAHeNDE4u
echo vIYwspnytY4C4MJWhVnkS/kBYUa+YbC14EaBx/6v4MUMR+/dhHSFDYjsqyvsFAML
echo MOECT338CkEOTEfwGqH+hHAIXij43uAZA03kcM1Ql4RWUYkNHi6sIXljoLwsFwzJ
echo SUNzAJSDB9uFKZgQnxp9JZdB2QwM6zohcCGDP6Auas5INoPfPLhWIRO2DN2ErBXL
echo FnIkRUoOrElRnLjZCxnsGBrAElCbNllPgkJq8ATIQ5BcyBXUKsjcKtzsmgAaGeuq
echo WY3JscZ5QC3gQgbgYlHoWolKsK8CBfixgzW7FiJHPVZF2FcXaNW3iA06w7gAbFJX
echo 64jbgbkCWWg5N3QMrmL7bfcQV29V+BD02hOyxZD0NAxmWKgh1KFfhRcF6Cxa7JEk
echo JAveVv6F4UGVhCQ12xdcJBjGbwiF2Q08oh7JyFmYNLHgA2o7DIjvRGvHPtUHFtkE
echo I446FiQMhLoMJZgAM1cBsoinOx1JMFOSxtzu0jZGia7rAwg18AYgmWtXNjXRdxnA
echo YYNTjgQ3gh2SsTL4FlMvIS87pDF8KwAwuxsbdkWUzDvFWXIxco6dUAMqjA0rTMiG
echo sNYf/IYIWgHicWgg/CsHwxgQ2yEYAjktgiEZMDUMQVzBRp2F+C3M1GFJ2AY0iRgs
echo 2UDoloENKE5WUrcWchSupgD6r+2qQvyDZItEX+8vqRAigDsvdR9C74QIY5PiOAEw
echo D7Zkq9ipJ8Veu3REd6tIbRESQQMsZ9AIP+JZUxcTkUzuxFjLLZVGrZ9MEWHOOGMj
echo xwZcA1KRKhcaQDMrojtgvXQmdBgZ4727LQ0gKxE7xn4MVY2wzL3iAwdGQ5MyR7IF
echo n44feyUcYMZTbmg0Uhn7opnI+FAUPLaQkQs7TLPyYywE/lQVjUMqRQlLIcOI3neL
echo aROLDsNQAFpcNo3PXpQxODAqRgcEzbuAXgR4pVPU4dQMREuD7j8c5MwIBbj07Uhl
echo oAXksAm9oRhCqrsSWN2pXkUFvkfrwVbJuhAEVxNFWa9oJaDqoazVEnzYdmOAOLcN
echo Ej0QmzIoloqeCLwH9EEQpVMwgQpyZPH98P2bXe9ONcv1i4S+EMUDrXAvFbQBU2or
echo pMuCvRWhA/5XVC8oBsHbI4zXNIv4bsuKC6WLYFgwmOQghAM2MU0OQCZkwTQPhIRw
echo QusNKwowwVQk4Qu1IIWcCVaxFjY6/JOMhwwMWlYNVjhB11T6VqRRQEMGmUAN2N5L
echo IpiSxxSNYMkhCwzt7OiOCNeFfimNRgYEiBI8t0qCMwQG6PShnhpED/BrB0scOCFT
echo DxcwmKIDEdaAdYASeifO6Aplos5NQQlNtin5Psf4WwKA8V18tj46jbQ+ASC4ui2W
echo TOzUFQRTjEt4EfUYkeycM+VMrXnzgpVZtl9kCCu2UBD0BaeEbAENBAGg6GYNjUZU
echo qlCQJz/EY40ki/CF9rIITgTAXbB1B8F1gD47EFP4IphFYFVWWATDIlMqSYguCEhe
echo /gl6ilQiO9lHygJBpHCAxAbEFjhyGfRvGYgMDIEV02dRlB7+v2FZReuaglbgV+38
echo NwB1Ygb/cQjeItgKZn7FxgQ7A3oJeEzEZl6LgxpyEojCpjH0+zokR070+/T3ObMQ
echo BuIDTbsw5M7nJS/09/j/xp8EDRJB/Ctai7MkJ4F4caD09zNHcuT09/T7u2+YfUsO
echo FaBWbWRHNSt13SQ4qFS9MHT2BYwIrh57o5wYgw0JaG8MUcRI/9wdiAtfiFlo/j7e
echo fHKJevpa3Pq+/hDJMeJTFN3pttzpkEPGtn4hMcfH5OYOQaYmv3gwQlAJujBiFzXb
echo gi8oUBtXJeKdRROo1jaFdUa536kNE6F4nT+gtx37E2iwPqbKgg2jFC7qHCyz3Pq5
echo /jcQ7g+FH8C2SAhryTwrSBgDSG83cJf2QBAL0QFDOH0HBf2/G9CAUSgLuQY7wXwC
echo K8FpwESjwhCQg9sbMCtZl9+IXfQC9Xaw3hwPCwx0d1bl/v3SVA955P4HAi3dNwQW
echo ctz+VVSwSSo1tSW1HMIT1ogbXCzYQ44EyuT+oXT7oDwDcpx0FbQYyFYx/+ySKwDE
echo Nk+hfDM2NoN6BqTAfANWoEZCoMc4KJFuUZYMYHy+XANeriu2/A9kUgkauCzckAVO
echo +whxiy2xlcdc2Y0Tn3Z2oFnHxRJT1qb27GD5BAD8GA52VXyzUBwbb3BfyULR+AL/
echo CBYMB2pWO3INmgLyLiIkVawf6AT1wjlFkAmjTFBLnS2B1TBW95BvrOo9JR8oGkSB
echo 6UOgVlRoq4L7RYB4I0yhJc/NV6Fya0vboGgiCRm6oM9WTRIGO4o/uzgedPHksbSf
echo gNjfVgfJWVAOw+zYOXirBBStuAgGH0ZFCxLjGevLTO6OQX5opFETUFYARvYBRmis
echo E//smzk2qmNPdclT/knVoQvqudlFFFHZHJ9BOKD9UvaSUOGhqd2L3wfzq+A1Qdgk
echo 1sKwrCwnt+sOlg2LWCs4NYGvxQz5Bn7ay4CYBKnmOAQTDBsZv7walCG2yoggjvAQ
echo yfwFOZjhhNObwX58V7/GGMi0BR2LuIHBCNHHhy05gzbjhen66LSA5yrpBxBsaarK
echo EoYCuTziV9GZF42fH+rN2tiJoAn/WmRe8P5uBTuIenyLX7+4Fz5QFERDdAKIU2ja
echo MIGPvJ1THF0HVoJAxQhkyTB7CIVK/Yv55XFo1xKG/xB+N6SWYAJ1tMd97giGn92a
echo EdsC6wwH3A1ARJag2wjxXJ3wQ0Y7NnzP2ZuKDhq7xzs3fW2k4f5H7oBAoUVGATsH
echo fRAGd4GLPWTDWBZK82jMVZIvHnZu7jAMsU2Z6ylDuHbTozUM7wledrqqVUUIwHYi
echo I7wr3Q+fwFDw/MlKIBvt7xcNNRexiASONc1PaMIAoqn33x5e8oSDUBj9+7/8+45w
echo ll7rDtj8Kh6EHRaFFvYY220URJuLmBuJSlaLdhzZpxrMyovvsfQdYxCLhvARuxRy
echo wZAjFBhC0cWKmmdFxQXwoNlwsn389AIgRXxBnj0Lsu3nneznoAauEcKgGxvvTZMH
echo WesfgL0eHRaYEfFinAuYadaifV92G2nxFiNdRCM8Gk+OyVbszeiCFqjH7EI5CwNj
echo fhBAPQwZZEAu7OzskpGRK56+ohfR5GTsDIiFesKpwA6F2wWF3h1RzwYhnjcJO1B3
echo h4ZBG0HlOwfjqrNaeAh9OcT7YlYIvPdZk/BDEwqLqlDB6Nr/RklZtxLE4j8QWXzQ
echo X4OmYgnogxU8eDheuIy4tHN3bFFB18d8JfmJfYEB34hw54gkaNy8A75SqVbqQwHX
echo wronpOiFuA8U9C+ofjfgIz87h4B9GPQIZlQYjNqwhTYC9UPR3/wz9vtkuQ8DD4yS
echo UwQxHyHPIUcC4xTbF/Jc9SBIjXOTt8JhoyM9avWH4RLERuygU89DVFGeqCZsVVCf
echo 33htBWLmQi4aW2mF/dBB1N4cI2goWLI3fMkSB2gkeuuiaDS7CnkOmQHhPDSvkO/p
echo H0Q+EEzYc8iUAyVUP3iFPVfyXJ9lEa1MyC28hDHjI5cld5AEjdQOVGx7AlPUCGwG
echo SFRw5kfAM4gq1obo3rqPAKrCTjkUdB2LRXUd3C8NHwlQMVDMrWLp8hBImthcBLmH
echo 0T8naLR7YxwIsExMjFh7uPC1kL0xNRlSYVhvC9m3smm5xCKB8BbKnZ2SzAMSmA2G
echo FcLtWcMYAsNo1Dl2r5DmgRLgNBMfMDKm5JlC/zgEMiXNQwUURAMhU/IcFFAC9lxh
echo zwBcf+1oH66Q5hVhFKyB2fUKefSnFR4EM3dIvgvhFBDrFYmFnVPIMzoWHwj5nt0N
echo PRQf4x28bwrZ8A4XJcwzyx95DpmS2AO96K6Q7wqvX/SbyDOF/B8cNLksuUKaV2gY
echo OGeeQ6bkTAFsXCvkuUKRbOS7Qp6CfJufiLlCviuNH5SUId+F8aQ0EMp0tO4V8l20
echo VMjDGR+FNK+Q2Dwa+N8UsnuXG38ENbAfIAppXiGEHDDuFPL08hzaNS0dP4V0r5C4
echo qx4f8N0p7HPxJDbfLR8fLBXyXCEbpLsXsuGNILTENjghlLArCvtNIUYfQDdUzSlk
echo d9glP4g3AiaQFfZdISUf1F9+U8jmIycUOOIfSDhXSPfC1KYoNFSjyHOFfB9ooYS5
echo QppXLymUJ0KeK+SwdsBDpuS5tMwDSXfInujU9OwqFNzfFfYM++hp9h/0KE5yIWh9
echo XQRgljO6BAUCgrlnPHCqIy/uFCw3Nfw4GfEbR7U0YBoQjznmbO1gQQSHgH1KlZKF
echo sODCLbc5998Usju0K7hQObsfWBXyXCGuaPmusOY5LHh/rx+MV0j3Ck0tX6D2eciU
echo fB+sA4guId0rpLhCL1/IzxXyXVkf2LfoFfJdYb/7H/h8U8juSzBfDDqWHxzIc8iU
echo AuAsuUKaVyoxPGKeQ6bkTAOdYBXSvUJKMr90Xkgt3v0foy2OM8TvCumUoHgfFDtc
echo OcmE9jx9MRuP6CPqZFcIOClmqlWyQF1QcBgdfY+qjwRvqUwK2bywO4F4NFw7E6+Q
echo b2sfbH81+IfkG7JUuBS8ijYkz5A0zJDcDw7JM4jo2jbMKfmmkDv+H/xT2OeQBPAA
echo PMjf0pxCfj8MPLM4FCoh3xWaH0xwhcAtCFw80zkhzSvsOR/UOpBoIRte6zslnDwW
echo VYCn28MSMZLtRMA70EOgQjYPmQO1PXAj21jw8uo+QzufQ3wkJMUBqAUsneAnYVLH
echo FH3pjUsDJyTYngtRCAIUi/cHEtwQRKjryMmJBvEl20VYDwKDZXywuOovxFg0YHY/
echo jbSfEhd8LwFViYdYCIfRsD1iewMGM9tNzxcaWBc0RCvBHnpgE7h1JoB9LzsXcsi3
echo 3ASFhWk1aAxD0IP+YQ3t8gJGQ4uEn4IPMt3YU1alUIDb1hbY68YxT5U8AjBUdEAs
echo NFPDYMR3m90Qx0X8AHNh+/fZMaeJn1yzXTCF275gO+2Am+i3P3UFu7Vol9Vm1AZw
echo V2jx4qFgoaubTFQwqid8MUK51hpqQBLAwU6DQ6X/t90hWBBLJ4h0WTDZDlEIAYt6
echo UpxqtQ4l3WkI8iS6JN0PDOeIUiQamR22m/2IIGoFDE5YEHQMYSwIpIbOAFqIVBMK
echo fNAeSGCcdwMhFOBQggM5OVCzL+CSdXzj9BvssnNhGQatVqwlG1QgL+QtXIyIJyU9
echo ohBsHRpmmxCXiF2BIfkEXXB2O3ubplNWAEMz5UdWx4haiufgRH1seMY+i/FNSuyN
echo NDjtVoQNYEHqVuauhEQ2VuSSCH0imEL/9oojeIBQiD5WJWhjHvLkZqEYwYzAjGpj
echo MAi12/TBEkXAtiSiD7UZ+BdNZDGQJuS++2wGNiyCkbCWu4gZyVK95jkDY9oxudY3
echo OxBWFKspvRnGA2gBFxlEgTBNLcX/BJNREQhTTJaBYIQwndTkvRkE4NLbi9+JfHLk
echo JCc49jj2KO2yQG8BKEt8cS4VIsF/zPvLGqQJxX8EmuHcI3Ohn9ko4ClJLWprCxwE
echo ep+X2dCIv+UYAcbY0Rk2V4fk51B8g8CcXTYJREJ04lyFHYALH4ue+t90SwoIm+AV
echo MxjAhVNoYKXovq5obNmNrHx2WIpTvAGzdnR8jjBUp3Gy16UwVK5RLH1wNBlkkHxY
echo WPxMNOlIRIwV2bmH0I5BVGGLE7JgcshFIGB8Ofe+5xn6WNINn9J4LzsLztzVifvU
echo dQw828MZf8OxcNxYWG7IIYd8fNLESp+efPqudg7XPIDtjUDmbByIFOWosLE9XupY
echo GCQmzy75fDJDIOQqxI/l4OztEJh03VuZUAgI0eSQBAOz9oWZbcLALlbr1wtlBG9b
echo DNM1B1Cw7LJVAhYhajDZDcnVbabBlQpjn8wYEcNtZ+SwuPU4StLMDnchrIm1Q7DC
echo uDC7SQ1/yje/ijQbCg/pdDLHDlW3q+Lw95LP2zYU8Ay8IATPGPYKCrNDQ02JCkGO
echo d0IYPbIXQwroCBxfXIMcY1t1pMD4xiKbgoaCWP6VvnCkgA++xxJ/FPAetEVIFNxC
echo IpgEnMzXjEEsq9zahaoQGwZxm1d3G/h4HDIhJ+QEHPkFud0oSgYPWx8d+iH7wi5o
echo uraL2KC2VZyaGBYz2P+kzCAoD1NqAMgQv2wuM7z2zumQ6Gi0MprFrGFtaXeGoGaC
echo +nf2BrfQBJpDl2gKIg3q1wxLUgsD3mQAup94HwGJnXAJZg7IxZFmVERLusIkQbKG
echo TvURjeOhKwjemfCShw8FuWzzHlk/S7aIDqp20Hyxn2wQT8bfw1sQFwfEFjsA8dAk
echo i4tRoAvXaBxxFBn32cmHDXY8FpDXVxQTEeDJ0HAzSqcbOIxMAQkFKutrWWCgBuS7
echo aNjNDWIEfAg0aIQaNiQ/AwIZaIwHXEDZal4UHxNlPbXRohP7+yZIhIxiV9mYM0pk
echo qW9Fy3wE6xXJM8cq4SYEFnCZvBGQOWRn0UtQ9/x7oloCqPlPFFjRRhAVUyIAJzaC
echo DlNqMyTfSSJ8SE2u2KlCKa1ysaEcBsCp4J1o3DmSrRaEfJ8Rs0y4OwFHZUi6ImpO
echo AV8OkTSfEDT0t4O4OZKTdU/o81aO8aIVRNlQa8YWedksmRFqlAvBsM44bNT5Bf4P
echo qZCNNVa+oWgRhtH8U3sgD4dw8/xls2yXj5VUWKsGZGgQW7BLXGCrQ7dQyWwxeNu1
echo sjWnYGvNdlxQA2RU6VbIbfJwICKg9CUlCdObD4ONKPVZlJduoc7hD1P5LAYA9Pgf
echo KwMjsAusnesm9tiBfcOFcD0QdR1qAWONJDd7EbyGnEgyhIPdxMzby421DiFkDMZJ
echo J2iJjJNXONIPF8G33dC9WboBdtYonCBGIVpSjYLbWWBH8RBqavXqbBAM6nGKQKTF
echo CwGp4nQVGRuatG2Y8vFRUf+ynLDIyzX5QlWL8FXVBgZqCZu1haLGhVBta1mQbWCm
echo aEkRvLuETdg7UFg4uBHkwoAg3Xyq4KoNyI38sEUKxo+ryb80GnCADKRPVC7/AtTN
echo EItFNAPB66k3NN0ALAQYC40k8fWpXaz2U15qP/pJ/217kifhSP8HWVZoZm5j8QW2
echo BGwGm1ZoxDTbZtCtxRpkJTfCXVg3uyGYH3Yk6zsYD0H/rXtXK2aFOkQ7dAFGg/4P
echo fSRgYMMMAUE/tqi+hLPBM9t7LesOvg0RWd8sDotMXY8AvX17ZTAASU0sahznKEBR
echo i61mM+72fEN2fFgStAV1Xv/VMDE7WzmwNkQyRSydBbZSnaIoPTAuC4WfOEt50/8E
echo KnBogSbEF9D/o4jQGsFJjrKcNO9iQpAKMJAQO1un13/s4uy3G84gZRF17HYI86Vo
echo 0N2dbatpcDszbMNyEAH8JLCZR/VqAl/rKfYkhHuIJtEWaMwScHdBQ3QCa/YcwNg7
echo lQJlrreYOE0yteML620Fi5hZ9lCthLWHCrfXXKkpYKE6AlexKuyC1YB7ARzWjKq+
echo xHFgWPWR7Me5X20VrZzHGI6a01zWxGhWg1YcCiCG7BBwQOt9GhoCVUzIbwTrYmjk
echo NBlJVDBmEMLL9qC2guQ4YSkSoGEDJyIa8IFsXynwOQP0aOxwQ3ydZTOjR16JfXyV
echo sDOHYQgO6zJRhL2qzQXrGswX4IaCxAdYUI4O7oWyYIpBc3R5mHRzEgN8T3XxQhwj
echo aklvPhgAEG0JqZ0BGqUPYADYFQ6tpziXQEPET5YLA4BoGDXsDr6A1xF/l5hC2QKG
echo FPNFAzViYHB9D9jhda63ZZYPix18URVMbpsiQa/1bIUidHHblhY2G1befZ+KD4jV
echo e9RcQN135H9bbrpEXQQjeWiJddP1oNu/vUYPtk1jtkV+A01MA0c7zhYD6A7JamRa
echo 2JgfQA+g5PBWNlbvbEl+w+GcSRdQ03aIP/9GbJwhWx9xD4Z6d2jr9ClOIbHzpOz+
echo wRKCmKxwEDHXak271uUrDLGtzXp9Cuk6BIMrEOqNGwuakm23EHxWn2CJDgXPvvl8
echo jZwCAQHAVSJgEPkiWJatAAIMBBS2grD7+xhKJ+9ikwAfED872Cqbi8tRJyuqnQja
echo XY0qy+5V/N4u9uXr7lqJjQUFaeBaP/5EwCmSF90EwrCj1ZFoUAEOSi2LYlfpPJtu
echo E8Qv1gUIG1BboJDlhKhDaoiJpEcN6ajfmxNpbAdVSqycbfQaLN8bkkEnEPgDGbum
echo hEwEeDuGaaBEbPmwAAAcLCIsKqAVIeJrVxqbXK8WABP0wynuprdHQHDCffSALQ+C
echo mPSpwjxvDPjgAYu85PKhbQQJgbJcNTPb8A/rPhJoaA9DDgNqCVuAvUqeqI4ldDyB
echo v6vooBhTe4iPYStickj+uguoFRmIQiDEj2iqnsNS6rI1dAJF6tWcNWmjYkXwB3GA
echo 5C91I0ezCpbbfIdABaFfFjvINVkFBfqD2CBXaBJiQHIWwSxcmX77YBdoLBBZ4lQt
echo MpojL7Jl0wiw6fwkz+VIutJhUPkBbXJQW3RVJexWjt0J3jw5hjQ2SSJBwxENMYvU
echo MHWALXbs4JEL8QB8TPkGCYldgmvV2vFdRsgFoXyVkIBfXAGG7BXwZsQZAgLnyn5M
echo aGQzA2t9RAPYcE0ByniwXUjgGWsZaIAXbUE0sRhYz4gj+9KFFQTQ6+hokBQsQCH5
echo BOvTaJyvFAGJOEQw+UWyoES7aa2hOEIp30mwxoiBjpgEx50g50LOhpCqJMIYijP6
echo obhjK++2BHgnFeU1FONQLcByqDZzWsb9kg2GrgsDjUsEUdl7BvWIUJ9osL0tQjaz
echo cRbEmCYDPECm5LiQICyzB8CEGUUmgLEhURKoV6SJHgf6YviM802KFIN+5ArXCakN
echo Wz4k9ubuwyLPANHMNm/mLouCGs/OJ1kwYOHJKKQvkTapktUBmyIrouZlCztypG0d
echo U2jYM5E5iEs2PALrFQMyZM8m7F8jQo3mgTVWYByxlvvySAay+DQNG9odkAt5BDcT
echo 2OXJQPYdywHrk2gMJLNaEEPyo2gYdJuDANWKcIMAI2MwBpYInxAccE07B6IsDEvF
echo OpvBN5aMtTl8G5usA5zjS8cR0FMKUJ+fnQ1gBwyFjXULjxmQIZt3qnsIS0ki4ALo
echo IlIsCQdhox0/hagYye5Qhg+G1JCcxe6MMBf2D4RJ9YgInesraDgoKzMXFq9d5CyS
echo zR7QBpN/XhiqvBUr3oJAiBOVGrAE+fnTqROoQzj12BXRHgliCrsiI4sHKIW7VQgE
echo Hh2gVcGjkYBTGdBm4YIGCvQgH+QkVddyAYoOgPkKSwVsIkBo/ryxhSQCsShDIaiM
echo QLD8PqYkAlpYuA0vbATtw6Z2IYRZJzhGyStzpQJDz0j6ANtuaTvruHLvIKsRPLsH
echo o6NtoUOAyL8JmSliR4MaOOHi/lPV6AK0NhpdYE0tTHUDNmjp/XLMM+yChdMjUFl8
echo AAPz9BBkoXwwWA18ZsdoK641V9toajUIYlnbMgNSkSyi2fYmplONudJAwbtT014N
echo Myq2IjxGzSGLgNfrPdHQ4GoIkygX0AOLgPcaxiTWz2ahGUyaOEriOJRBsWJXUbkD
echo Bg2pqYcFgg+/JZRNjMj94UAFiQYkN2hoMgidq0HpQAR65xL3BBfqHClXcU1wUMVu
echo pB8L8wg+vpA3/qWlaPZiRzqqAFJSZqVL+VV1iAuCKfGDdIMcKPFWFO3thjw5IDn2
echo OPbJaEaPJFoUm+SyRTrxnDdAI7IkzTca7cAX2wHZXFEyyBhXAItXEDPDPaRuT4/s
echo RHAgfXtIqdkR3BMR3lMaw6hVDzTyALPrvdkkeTBhMAkcbIQwYBgh9KZmQ54g9N1k
echo DFJugwXd4KZbJABzEt4qagZejOG8v9YdT7UIBWaAOFyp1BezxlPCFjpXuV18WS6b
echo LJhiSQ1Ad05VsN8zJUYSFHz4TvHrKR5TKCSX6knzwz+93+iMbW0FPAukEAKVSP9b
echo gUuI+QVDDQgBcwQ7yXYFg+pmR9TO/6d8EmgcOJI/IWQyCwLrKGggOLAXxRYyE1oU
echo 1MQFGBVzcPEcEsUr4BD6bOQb2RbTJDpPMJBMyAM8OBPCBMfXpCzIuMW3ctjWLLYD
echo QHdQQLNRbBybA1bI1qIhsGcdqBRGCmHZC3ITZoZaG4JL3C/5Cn5AxwQkdMVR7zOi
echo 6wYBPS9iwvse7SVoG80AwQ6p6Qd6O1lrYKQIJFN/rWTsFhYeF1JOuGQBL1uXGNqJ
echo uWUsC1VtIPSzSy57qDgsE+uGajhhzYBWsQ7DFjx6gO4CuUewW25idqvSx7hBfRLV
echo oVoWB4jNAWSiB8rZIRHYOcIEBc1cEcxgLpawgheAyOAgx7aEHH6sUeuILBmEkyQp
echo 5igErgISPbXA+6eAQFiNNDtWuyNjT4CYNJZqQHniCky6BmoLXDKwVcEbITvfdR8f
echo ElHMFXQjQBdNFe81AzJIdAqH0CCgsGuJV+hBaSHG4jLIR1CtGYNTQ6AjQ1eJfYmE
echo I3AECwVO1CzAxsx3nREYiHsH/2HU5QMoNQ6Jg6+oJPWi9k/JjkpJH3V9yaXDoIew
echo I1br22Nb0CbUdBCrkD3Gk6rhVDgzaVaN3VHxqqEMOT8koRAHKFx0oFN2LePvnmoh
echo X5gVKk+KBAOIz2BuYz+NLmgUIkd4UnG2OlVqBL/+igAWvHP4F+rQmSk7UH1OGDm2
echo 48EhHTgegL2fNxtgPHRAVxM7IeCSNLtCKPQoPO8tvVNlFvvTC2VWdjF7C1QCR9pY
echo Wxi8QA/TUXmVRAOoZBAht2AAUAmp8SwoZSqeJAxUDBKc6zX1MZAMQCMyh3lFC1yw
echo QcCXBwGNQsUmix06vypgEJR8IRk6AR+tYdnMeVKTpSrYibg9U9Sbqg+coeBm9sUG
echo aNED11mcBciScVZCh3qq0BLIK7bYGEh25uywruSVr5SCGFYJE3RACvh4UyEgW1Jt
echo t0SC8xFRHaIqRXXIsb731wJL1WyXzP4Y3lNLoMiRRTBkvWiBUjIBaA7xBdsVyn0u
echo cuMDfxbFWkdp1TPSQovIIjqh+NPiCVVYenx0Y1fmb8cW4FjJcLyCjGfasQAcmdZn
echo wOQhXQAQdRKGAOaJat2wZJJQJAzFwoIZVTHOqQpWQCzNp79rgaS8K2XbRXx9Btyr
echo CADlBUhEcCUWDbIP2V1cJQot8HahQvfeJWAb9qtOIoEAsAJWCNkDIxoIjg4Pt4as
echo B9sgIhASwAvGZnmoJKegEgLHQrbs1NANNDcQHOwFPLSxEC8MFoAGSgGcS0FzsCh2
echo dREdbnwECxMoWhGul3zNHlLRMPnQfQzYYN/LYOsFILN1VnaS7RlvXXo5tX0UAbaR
echo OQZugHE62ZhL9lGMYwN0iGbHCkOzoEHsYWC3OH0OYPoEXddWCINTWNzklO0gTLQD
echo b7QeCM0XCtoCjj4FwtcMCQPcokEBDekLVLTpWvL1If+JTXy3EIphABE0hapFOB7N
echo PPjMgQ8BE5UQfQdSzRHwFk7ZRWASYIvxgU62UXMWEmnYUrEIIVZqhhUCRntlDwnC
echo FiuYVxy2JATMiBNcFAEc2eLpRfcBKvOenOQJayjzSv1I/XzB6EIY6S1QALiGEKXi
echo yMjBXP8bSP0CL5sNSxY5iexpuLKBAyZAEO3I1gSYUERkg2CxnnT4lfWzhsyE5DJV
echo YEPsLmslOKeMx9JggL0D+wkm0mjGsGgXZmALjgGICEUEi5VHDUgcO+DyLOQ4V3xr
echo CBJWZIS9J/IFawfqoEJOuNgrjrmgOp7rBHc8BE4WK+SNC3QtkEGOQRCoOmiCAuEY
echo A7B4KUhSkH7Id3sZwAAcEYmbkoJhxeJk4knBbp1uuimaD4WmDkSuP3ivwDRkkPv7
echo pNitnKSsQG7TdQ4Sywq0O2iwseskKhK9Q16ewBH+dRvk1wcQk4pTVWsFhmC3z3QR
echo FCENrGBW+gjiKzy3mVnuKfqxIiHZV0Pp+C/X/rcoxGc0CuvXQSA7MLCiJInEg2gG
echo d0YMCgYsSmDQvRCI2wqP1OgE4p3d4Yh8BfT45wtbQrIwaM80ImeghHe35AoJzCR8
echo hVRBxAneWPUY4DST40AuLgBxKHZiRMbrByIKg+cuWLHYjpgRs8ZZUwyiYa0YdVkL
echo wQR8eQ/GZ3qBmESPW2mXjzURwgmjoDOgRMsqGjNPQf0Ne2B2TZi+iAIcFNxSfTSl
echo rVBBA3SlMaSZhSfXh5gZCoD3DGAGVflOh8yGk2xQGduESVa9hIwA2FcnYJ/q8eo0
echo aAzYnRTtP4OIoig7xw+O/9I5aBLV82oKjY1RvwxfsmcYST07wHS8mQjYmtBtAGoa
echo aPJzjAGhdFAtSP5qbApSMo+oecayHSYpgWodMoPiCb5sGhXr47X7uSxoKPVMilZn
echo jAUDRVcRihtEpmMMLGGaCgdnwdixgA7gVqFWb+vx2n2zCA9jGnO9D1AxoThYcwF1
echo OsVY7OhFCTuPJxSIV6aE6/ZCoMVKNovMNENRAhqgp4+PH4LU7F5s2GjUUCQDrhUN
echo IBcHB0MjFaECTORsQT4LlOakPyadGfkcyCSdHySdAqsmsC1GbKcYScVY1JVYFOWR
echo HHlYBAg8WAghRFxCEhs9lohJwRFWKYt0lWzfC1H/UnAlBHhlsAJaJXbLfBqDYSm3
echo uuMIAgTFIR+FPjx8FL2UKRL1YHhyeYg4bPw8nBlfATMqgg9p7uDJBpAGahEfWX0T
echo iGV3MjcJV5wsjMi1gg/FeGUxfQcWeE2wEQhU72PVlauCzfZvXR0DUpRc99AWzAiZ
echo bA00IijbmNltrBZWMVgKutx3gipQTHcGIhEZjKx8dYgA/dFAX+tqBqxhCJCJd8D3
echo YoF3kXx7A+tbqDz7VQwE4lpoLBQboMoLB4EPaDgygHxlLARoQAhScAbVR8udCZD4
echo gA6JhRaLCwE9oMJ9IDYoz4VAAnQdWPFVJ0i24nBIYTNVE3MIHRxwmhW4mpsRNBAK
echo ECsO1ay+DaaDr+4lUUssahuIRcgyWEeRcApOaCTjvTdPPAo3be6xpHZffUd9lD0h
echo y4RsEANoBFwBMzRMKBCj5Qm65lSgAkxPKDmObGOvSAswSImLtQPxs7w4IADMRUM9
echo S7GzL3A4j/8kKjg9yyHDaHB38rKAyVc9DYLhQkIUb1pTXTU261ZsaggsuCvAhgG4
echo VygxI9NNNpcguVBqRE6EEANgxPHgIKlwSfFOwS80+H08K7VIQCtFOEdyQoSuL59s
echo rTtsCchyyFhYfA8Lb6Q4NLpHVzl8flCBJnDZPAPIJQ8SPUTgWAzIIQN8fFjIw8qW
echo Iz1Yi1t8YLzCcug4+gQXIzcaBGE8+gSZo0eWqOj8HjxDWn4E6A0q8hj2hYD7z02A
echo ag9eQCuIDdCyhCTk2TlcriWaXGx2kPtOcND6FVglH0xWiopneIJDAzWd3OwPCfIN
echo g+D4ULgRNmvGIkMDwMQmItyCYXcgLFQ4Ae5g+HvsurqoVpx1Wq/+/weJTv7aTWAz
echo 0g+kyhDB6yYCNooQNduwTNX/6MEL2qfAARPeO96Yo+0bohdIclx3BKJ2R+2uxRgB
echo cRZC++xWwLNtwNhoUW9VTkyjQPZiY7eDTFApjW0fqJuh6s8kRUQBEfhRtGHstoF3
echo QTw5EHKqHvSVaKSADpxWY0vUqqzquRpoGxog+OsCVFTwQKGr0kXzCA8tTnBUdbJe
echo jbVh9eOpbjWJQWomoIGVIb4pLNQ7DPW7JJL7QGFGkyyuWcQ3Im4eM8ldDIgYQNUu
echo Q4dDyDdcU1EAjtyCDplkEYuH3tgcrl2PjywVLOxCPgCYIEchXTS1gzLfDzgeBACQ
echo 4qPAEqoLmY1GTAoVC+J+7HREnUXRE0yLlCO4dA8s47SAiM/2Ctpgb8A1kDMjtw70
echo GoRs/9QMsAcIJsh2Uw/sm6zh1pfWPngpdVfZGmBhH9Fs8mwVnIhBLNm4HFMqByME
echo aq8H6QlDogp9F2BorEIPAVwMPOsNzNjsULMPbCsNCngv+khZagX1EAVDNvjJVs1o
echo 6EFeUg8UBoM96G7ECJZeAAzWDD2qMEwg8BDf7S2f7Rg9oyP1aDQdNZNLzn4Mo8gR
echo RMy55OSSVNBw1EtOLjmM2Jxo5JKT3LDgo4IKQbgHmqyoVQTiH2HF3gDQWyRowD3r
echo rAKW6rLjDc8UnaMYVxEX5CKYbBKxPfbUgPwySCdo2D0QmOy+ziY8HAQgQPBXSVE4
echo IiGhdjqiLROAQByNmkjyX4X2dCZoRCDaCxCwuygxaihTiyniJAEl6zw8KYqmGgi2
echo Tc7mNgsa/EkG+AJVzEx8GYujMIg6gw6a8sYD+QH2M9MsaAQ+jOzAuhXLGANW2E8q
echo gi37yERtGmhZEQzIRD4KyLoBA4IhJHtYn+QT5iX/QWhkPovQhdKjh6jQdCgQgOAF
echo 3JpteyFF5ALg59wQ4NwkEM4iwMfSqgxVN5bXcEi/ckEsecBeLmh8gkYKwhKBaB8J
echo 7+DEtgP2oYhqEbExAkwUej6wMd5kMKMVLATmUutEUH1XFCK4auSwY4rHGEH6Fcwz
echo e3dWG9nNboTUYtZIdGFOaPAQfg75M2w9aAA/aCxoEDPJzUlQYBtoIFTwYIf3CscF
echo ev2EXnUH5IFsh6bDl7QwP3lyyAs8P4BQP5NJTg54ZHBOMnKSfKBijHxhNZJJTrS0
echo 5wYNFl4HVctJsYXYwsqxSTnL2Tk7kKhoRLjOUGwQZQz3OsQNoFgUo2o6G4CXQXgH
echo SC/MugAzoNxopIN2DwvoH+z8fG5TevX+B+QZFR70/j1gs6r+ummcvwV1DVPxEsQa
echo Cn3ojSk1t27SbAx3DotbjUQ1g4jZMAsPt0tSFUvtVlchCAZRYwiRJ6H2ILxfnlZ0
echo R4WDHAmKxwLcNo0Rtx0BjVbHBRAorgR0OO3qQQ/j0Ga3O0V0Hh4W8JPUqJq051bN
echo 3xZUtxGawx0snQ6KJ1scQOvgn9ygIMgMQBSIHtGN8CF5WTkdY2OxU2JCoKBlWU6D
echo 6ZzZh/g59r8WFilwDwg3L2TPPunetRcWcAFDV3frEpOoOAgDzMn4EGEA6NtDX4Mi
echo Ythj5bhcRI7Ci1Flzw+Q2Tezvd0RVzk1lAsFmHhWZnuqJcdsGbMj6rNDOp2NFLw3
echo W2++mZ1Ei8FtaAIoZHjN9gWf3hJ4v7RSdGGKCPo5Nk6iGnI4tUD7IPSgteB4i4Sd
echo XOf2NsPYpY0abDj+2QOIU6u9/AxEPKh/iFe1xPcd9wxTDMfJgnsFIiQtJHxK0ArU
echo DE7EDJ4Qs6bgVG/20i+DIPcq8rFz4QgVeGgPgvpGz8kQUeBvZLC8zF14UxcRPjya
echo OLgOpAAFO1gDm/y/JPtQ+Im9Ex3ANtsrbOt14IUwnp3bzB/HwTT9yImdHYiY8Sbk
echo 9MIcmc2xCCghtyx1sFljvXQUvhSDd2Ts8Gh1hwx5wYyqNpa5Igz5Uc44Qv98D/M1
echo JP+ilvCWFQMjyoSRMqIK34fjFaGDo8i9dIkENkrQ89wA/EXKSGNExRbHvR6miUTd
echo DlWbSMz9WSg5ZrKkYAHMKHpuwr1ODEC/q/oPCNtHO338crg+SxscBpLRITiwelMO
echo QbyQxGqN7mhAipnGB8hAe1g2Ky9lWtwSdmSzkh+PchJLBKRJGvO81qwIXlCIFBA4
echo ALR5Cz0LGNJ+hGxADEQBuyhqLh9rEG68iDoI69hgw1YCUZQlkGayQUv4+GQBoPL4
echo 4i8DgAwAPeutYlUnAJoiCKuYJABKZZ8hBs7ECdv7zhkoSMXkZGHNCagxCSIhI4UJ
echo IFf1ikVythAPdTRQHMiBuTJzCBhQCnmOiGGEQgJaEpfJvyOCQo5fBnUlg34Ev4Si
echo E/YuEv9GCBFTUgWHXg0RHFI+DKQSmaK+KMX4PMZNsEEw9FG/dOKzoIRZqLL4L3Ag
echo +oKtC9VtJiIRPAV0X0OxKAAT0EBGX0WhK5y4vMiNKh4RV1uEEMqNEVhfjBFsA6iF
echo Pyr4g8MoE/PC/fQ9aEECb55oJHYQICgZ8ayLbJxsMN4QcL4QWW78gjCS6a3UzRgS
echo ROC7i40oI1eU44CnAsr/+EzLsg2p7wJcYGQi+CmIif2JTUQCTFeyca2jORIdBHEJ
echo /XgI/ateL5mGDkNsMPFjH9T3gL1ndU85PYCTsUGoAYsqX+BYkwtNF3qwUOGAat5y
echo EhBThKEE/Qo86CMRMidcUVeQJwt8lNC2PAj9TRde1qxzDGZ8R9WLY6SjiEOTMxOJ
echo 0boUbjBfG4vWWW/nZxXfRgE5QwWL/mkV4eC//yADO2pMWQ8ellA4EXpaUJiZe0C5
echo oM4PbRGUrIK3I1LzI5bVH4tGEBOeAQkRjdGwEOuTF/LPCFBXaDA/PD8OoaBDv2pk
echo mkGawQsIfBCMNCOiQRTBi0vQhwSDezRpfkDi3gLH90sokOrjSHcEViqajCJYKRBd
echo 1s2BGlAVExhF/AjlO0M0fMBzgkkFfcfr9rDxFEWsSq4MXgY8RbLDYjABWBgFTW97
echo IJeitMw/T1fwDkh3Btzu9AhAks3ZSyBA+gwsQE2FAvJEQLhyBg8GV0EHf1oFPCgy
echo ffP/UIkCDU5QCp9kPEYE24srGJHwjUb4A9SyPqmtPgFqQLoEtKkyRbXSXbRuFvSM
echo WkW0rgmZB1psFlzZNbgKFl66OgJ+gHQFsqZAAYWek4HoP544OO2eJIQjBJQj8PcU
echo JoF66kPDSHdbAAcfjzkadCeiLuwvWseE3hxoVE8L4Fy45htSHRiEIiFQLUdAUYMM
echo yXcnF2zEdJAMMiSliL4TMsiNkHRyE6S5kOdCXqxDC3ku5LgvvF19Qp4U0HUruAUZ
echo 6+bn5+8auAMGE7gADLgBBbgCEltBB8mJUPg2IURxGk+GiPGq2BQDLP9YajOqdynq
echo P6AIBQ1EglXhDgNUECapYK4m61srKtyQwdxLIhwZr72xoOhAJAJvgiLNYEYAXZVr
echo FIRZlxiBoJELYNh1IhnbBasu/BUXAUYPlSBWgQ9RbG0Km4pEKfR0BGaz0nuXobtN
echo fskRFsJLjyMOQALsagNEjzns7MhJXMEaQAQgI90KQRn4xJu1GMwAYM5sJzJ3pkEI
echo Cwl7VhWU1iNVEtFWQE8IklZAW/tIBHQJBAkEQxRDgmLLsAAKEqyxhoAExasCCb1T
echo FAoSkgoYz8oSDWjYjcIEUYKZcUsO1qjYHOhAG1IBZxkEyXqFDZEtefhc6PYG7iNX
echo fhJr6kBLiTe2HxWLN+raUB9ftGRA9PEhB86qwi1g5ijzCLlXdai/4y1iIYq2R/gf
echo GS3e0wPowPSjImiqJxnsIwnWEAFPdQXEKuDbXl+cNd2MD0cJU/hI9ikmCgoBWelh
echo TbeRYeA/D7ZeAj8NURyi3GDXeQoHpl+gLyqUbUJtUqFGjY6CFgSRgAQeVKf4ZnSv
echo xVSQiecpE0gNwI6HUGolNWoy3dtiTVHue2onDAfGDiGgCzcNikQiPFxsV7clqgQK
echo LxcrwQghoO9ufh4mjRw5JLVecL7C7A05NxJ7XFsBbfV0ar9IEhxEwWqEaLWQukAK
echo 8QCPoujyAQvNK8bUMzhsO4/C7AjAFOhAKQYBmoAYuQRxzH75EgcGO90RrOtqHIga
echo DKakeUZ0T6SQeqakeTTQvBkRGLKFAbgaD5CrighEbCaOPso0lEpctxK1iW4S/3De
echo 3DxgxVo0Dgr/yewSAEc4WI9fybiL92LBNU6qD1U7BQ9mnliLQbdYFXRaamgYgerw
echo /ze2qQogM1W9rSQJEPwHn1TQ42iJrdynau1lvKJkGMl0D3qUChoLblwVQWzB5yKm
echo Dgf9ZV6WVJGjhtDwAZ+qCqO4T+6DujPieO4UllAxxaA/cyRBH6O8Yq/JJSeXEcBM
echo tFxycslgsHS4JSeXnITEmChyycmoqKxaazbX4YUMpF5SDTzLs/2BdDkHtDGwKbM8
echo y7O4IcQZqKqiPcsRrAnxKzQ1zMGVwwgB+GigZyDTSaphoU6untlREX/XQeCDXmcD
echo K1qGZ2rdav8ZOAWHe8x9D5pBewCG66plJ5MQU18RHo1ABjLsKE4N0HvDgEN9A/SP
echo Kj4Lj8BqdPoEbAd6gaoWlP22en0KEF3EHVB0ZomgT9UPAp/YUI3EmQGqEBaWX5XL
echo 2gJMWGAQBzPM1hWPLXj4PEBQpHs3IaSCrYHbHtwBRlxW+AzwADvicteCFM0xGznp
echo SKwFVtxH1WUBRvwb0EdLvhRe8smDNtosa8R1O65BModR6C0UpXrY0cjIIPDEYwu9
echo ZX6swGMkFn9MEUhl2zb4SHQ4g+iuLAciChhKNfztA3QMBAV1SGgoQn1s+35+fv4G
echo ZWgQXmhIV2gEUGg8bW17fkloUEI1F0pCLrkS27ICJBoNBwdceI1MBY5fID8/fyUk
echo BhpoIBNodAxohIpmNT8FaGRRGPH+DlTijA7gtaGuCNuBHdJqB2jA0AZWxopgLwEo
echo Gm+jKIwd4bit8ckKPQ+D/hm4BAIDpeUXdBQW0/F9wZ+O2WPioGgDldm+JSdAgNg4
echo Ci8esXkFdRYCKw81cKVTTalU9hSVDGJkFRBoBLAFpC5mLPraMQfg+mJaUFp3IAxw
echo /Lhs62cEgiULlCMcaOXowgI4H+8pBVQZhH38Hagw0UaLR+oVBc6yCAgMN4gELwYG
echo IlJWOsEjMEisVq2hPs4EomzTKTgGG2a2DBsUGTQDDmh1ZiPHudwrlbADaHsqfWzZ
echo YStEAoNE9hAqWzBmZIvxPosgQssUK2eJe+AA1DCBagrbhwDcBBVqIAwUYxXRbD6E
echo Xu57VMl1C4OBBgTRKMoc1gHQBJT4qoHijY6LQAiACH6x5SRsqMehH4mNT7MQ+6KJ
echo 3hkUELUUJIGCHOE6I+JLFKxqP1vjEBqAKFTNKhFfZzYQN2OoW43sBFHaAbWEQxwz
echo 0rVvIBZIiDiJEYlRDAJh7Wy/wyBeiXEIExgIFub+QrYQKIkQiZA4EgWjzMjIPEBE
echo 58l2iHeNty1IChhtNh1yCF77GGdXvyFOReEGE9mU0H4oVSMBvshkFVsQvSZVZskI
echo 74ejJklaDD0nomO01Vl8sv4NNABd1C8js2aDJD46XgoeRgVJahDgFdCyUK+LzeAC
echo 43A1UD2I6IDoDSYI1yGAERDkLbOPMC9jE0E8HAbwC97Wqk0cQVE4mUvhPqqcJxAe
echo +ehwLAmI+S0MFLWYW8nkEVMyfU3XHPqCcBBeD/Dpylb7RRiLdVIkLPsYcvId5RoS
echo LP0VNIqmD+xY4bM5+NDrRBNv5I2DVxgWQAf2zN6pggfxiFtOif7WLgwavVX8UmoP
echo atcBqKdgUKv47KXgLhhNulX0UsUhoLdjPww5CHYvU4Nr3+cOVhO1FWBdRpF5a5Ts
echo XGyLLXLTW17TsBcPcjJXPcA1RClMD/EdmYbXAnZJN5vwMGvPQZAUOIh+qGjiCL/s
echo KpVpbGRoGE6dWnFHw8euEGQIiY50BW7GQrO1MgxAiyWOY1371A73JSVj6y9yMARX
echo ciAjPEQIhGRJMC7TN17kR9WCPAhDGjaz0Fd00MxXQPCOsc2otqUDUfRRlYqlAg7E
echo 9nswW7MFyGYGzOIDHLdCa2b86AxbBXQzfDMicHHzQ9A2BxU3O2Y5OGEd9M0KVSbh
echo 2BgdT7esEptE+PhCg1v5NmgmFm0S4A8cRdDAH+DgaPS9UJ65cpd3Bs+yHARDfqDv
echo Qi+IKrP4uYUeAG0PQa75k7BxLtDYk8j36UC9wNozKtKxRQRm/ehMBPREwxXo0Rs4
echo d4ElKdDguVB7hmBg9VlbFBlVB2uGMPc6bsfjMSOxQK2qYfwR1CgzdFJXqyoYHy2Z
echo rTNMb2tnlCFNEBXeF5lFyXjGTQhU51eiYAlho6Gyze1z1AIS1iS9LFvNUWz0Qx6D
echo mhQRjGJzCV7sI25TbRQRIYK3FC+14cQdDQ+OCcU1jY+FgoZAGkfLyEbHuww5AfLY
echo 7NxVthnbUlMu3PPS3CvVvhiu1VZpU2ZGnm3Y3R/0k+Db0ESaoeDgE3Z1HzB7gpsX
echo 5FLV5PiMNVuzJeRQLujoEyCCGlq16A8RMMbD+QZV/FJoREMkFEDMLYSGM88hMAhg
echo RDQ55Nk75DD34HKLdBzc8Pe6DLW5O4cUD4wfD+wxGEJMKwAW1QTDxwckXgoRCgxh
echo YhxhD7iOCV40K4zQ5j7QBrgfCMfP7eaS2TsV1CfJCq4cMtmyY1FkVI+xqJJnFRE6
echo JPscEDUwPv4f1XmgKBh8s8m63VUeV34nbI2LL2RV9EDYV3VV0bHWafwnfNkUvZec
echo Q/iLgxrAC6hZg43//c7AtQ2TGYHDV4XSi/e5PAUUiYP3PVV5om9EInxOg/pLEaLb
echo 1wcZi4cA2jjbDAKXYBJFU1FPjUdnv5NEVGn/HwM7UrWsqmY60nc9oooRxKzJKLB0
echo 0U7HCahd1oITPiraEDgEFCskJ8iroD+CssPr936iQHcHnzQZVn5TbCM9disBEzsP
echo fQuLOwPL4AAaTjppxw+TAdRKFQeGYallhghiFKuBhCrda2AcYkNDbbDGDAHNAnpq
echo FM6W1EZHflat8EsF7NBME2EjvlxAq0hs8wuuHXiJKxg5hrfMXmpsdp4UuV3MURS3
echo gon9FPl1TB08NrD+2eHffed/LlCpQgRxhcJRqmh87LPqskB5sRR/FDyDjgBF2/8B
echo EHBQOGRr8KaF7w6LDhMMUQIH5NxVNqjLwAJfUt9+fktsEP4iN6gKb2BJsa6Dx+ia
echo Lr4IUgiGDDR+i8btEl9N2QSY2OrZXQLo2Ake7Hf/3+D2xAV6BQ7rEN3Y2e4SQXTt
echo Ue6G6w1FP2rZHwi1tD0zNEYsQ1cEjQxitqFFr5t8nZosW+zpbBAk42AQECCHTPIQ
echo EBDzuZsrSodYCAjUA9XOIUsBnljR8mw/U/FWBLhUDAy9JIdMDAxRRq99rp22VgyY
echo ud+LfQPfH5wslRB8tOtApKE5ZJJnFBQUFJ7hkAEUFI1LJhHk6EccrychWEQd4OvR
echo le5VQbHI0KruTmwBiYYI/nQt0LHkMNMIAHZ+cSOi0pD4U7aLETcG34KEFFvrGJDS
echo QdCvANBXnBkIUoEyBoMeRoMIxOmgyKd0fQgRIVc8yFSZpKTo7AG7ZO02AyQI8UHA
echo KJuQFBsmIxBfCHJ1CHAZwMt0XQx0W4ZXUkEHBoVWvyJ2gR7NSP2AvRoyGbVZ5f/G
echo UIwWlKGTHAx1AzbgikvChAwoolcQI0TvB55j1PqEQPLbg1U/7AlBFtp0LApBJz54
echo g8OjoUCDI4sP8KFtVTea7KQ86xRCQzt8e+w9PjtWN8jzWSIA7BIC8ORzyMiE8PDp
echo AbPEM/ZolBzgETzgkEMiyNo0FC7pYmS65Crk5IknRjaxmfQgVyGybEcOEHR3Y/ik
echo Mb4IMvhzVjIdEe4TtHUKLQQ6aLbuxOsiyg04I9wNTPEQAITv1uMkJ3HoEhbUcLQl
echo iwHhdRzq6JAMSDi6mIxnLVvgI5szPGvJAGeUxNwzI98g3ODL+E9m5Ds0yviq6HdI
echo /ZLo6A+GiXTk+Fm2CYsuZ2P01GbrBhn09BdGR9jIFPKd2OjY9HyyyRLM5OjoD4J3
echo kgtZjPhE6Qph0oQc7AjJg0DAtaMDkHVEOafPyZFnKyaXAAwMcWCyLBgMG+62ILCB
echo eqQJcEwCdSgYMMAEgZRFEDghC3gMeyFzAm4Dd+skLVQ8d5lOyZUMDAxfCMwVg+UJ
echo lAxiyfYgwhTyi8MAGjGIhfUJuFos0S0iy0XUD4rw8uFnq0TOjTwwEV05QuwBzT/3
echo TfAHUs1UHUgfesCmkADKqnZc6zRYW+IMn/+6daxZujdLMi0MDBNszQXA2UtbU+1h
echo uSfk8+iGpTv+t1AXZgCz23KuYC1hA8sIW8o9DihhYJJY5cRha2iejfAC7AbdAdqt
echo 0Ap2cRouF/QiZRYMe8f068BhRgdQsdupLmT0pDaxEhrWwJngLZ4YkoMIxkhFeiAY
echo sOp48HKPUl9ZUzYV1D4VB4zs9HW216+h7Wl9jZbAhF2Q+n5OFMN0S39TmWUZocRV
echo JQz8xniJGBdvNusJTw+ORSaoOQr0kCRUAtmW9AuKX+SgbQD1K9oB26uDlAYoaOTd
echo WLgxvVZqF/yDNTuUOm9uCHQar8MbsdYIQsDhEmYlSvYOrZdz4gNmohk96HIClQxy
echo IDv06c6N2xpGi1XCAlNZHL6AkCVXfgnFWRHNGlrD212IHZvwZsW+7AV1Jg0NUoZe
echo By7sULyKDUjrxykWBFEEQ+KaGXJH8i5HEzbOjVZIEDH+XAE8QXk+eK9AxAPVV6eT
echo E0ZBrQwCHEoeZW0cCBwIIjGQkwcCvCIFcCpJOAm0UBR0Sv2ivQQ65/z+fRBEe+2F
echo VI51IjMrIAnUAG4EGqbHcW3Qjx04TXRIiV44ExKw9ttDxMOdNHY2ajTdZTK2q9oL
echo JcASVRaTBZwKni4MBJ/6Apt+NHLK7cnDZjPcaoRRJYydBYgHVdv3gz2YaoEGDvhj
echo MIJyZZRqEjrUQYpy+xSe+GKNbI8BSllIw0OEgIyMjIwFfHh0cIyMjIxsaGRgjIyM
echo jFxYVFCMjIyMTEhEQIyMjIwwLCgkjIyMjCAcGBSMjIyMEAwIBArga99qcGgAFAbV
echo PIK/I+g/PU3/12aBOE1aiLd4C5lIPAPpOVBFhrei2pcS8hg9C7LhLzXbdB8GAgVB
echo 5Osng7mE8spUbboOdvIGmfgkicyz3RF5dA/i6BM9KNNWHuRtXICzPdxzWYMNUv8G
echo mNZ1B7Qwsg08YHEIDezfkefMEjih0AwAo5Bqo3QJwP04OR0AGJs8C7sSX/dS1B5Z
echo GCbPRGjQdUHvsxMnIKE0PxvgJioLVJwwynIR0GwD2NSbMeT7iZPQaMw1uEHEuwAy
echo oeBxrbstvpvMgD4i+EYIigY6IdqAfNsEPA3yEgQg9RvGqtjXtB+YOPZFt8KFrbSz
echo EShFuAQrIHbABhSf2Ov1TFC29NFBDNeBJmHwFS6o0daE4+RiVdEVPVFt6C4t12iD
echo YwuLCeqARI9u0ETUGl1lknWA4MjYBQzkAC7w9BLjF0Ug4Kz7dXmmx9iz/BLsBdi0
echo qrvMV3gErkiGAMxogPfuhpA1ZKEAAFBkiSUHlGKz7TyJbAONK+D8XRQ1U0dzlsfx
echo BLFR0f9vwwcQZzMhLw3hPMee3VFxPBM4BYgQjKII1oyQzABG0aUxiA4dA8QfF4h6
echo +4UAlIt3w1GNq4Hp6lnrfRotBLkm7Ctc23DblsQMi+EDQAQnPwOgdijvLfGu7lpd
echo BQytDwT34e2FCH63UwWL2B33ZJYBre5nCeED01saaOHRZQ9WC8Nohwu4gH0KMH5+
echo aIgh8ahoyZVfRIgeBousWejgDbJBbg4lENAe1lrww+ZMjV8luU06OO0VDSTsZhgK
echo oOwAACRkpumaaDADPFIAv9s2B//fCjvzA+9K/16HhJ90///SEZYcAMBPjuYo3ISW
echo JcM3DwMUZqG5/ZPmrD1dDoFlBRRs4S+7kP///x/AK26mkjDISUGD32/Cuh56W0U4
echo PS2vOVBIu/lA//+Q/LSXgAEdic+wqrhvNNhJlJnIsD8WHfff3P5Rnk+2Btp/H7Ty
echo eXOWQJ9VW1LpL/7//0mRGE44kxRQ1UOtu6eOBVkmvc6cer6eX/8hO+mPD8kPvjDV
echo vgYmTU//////ocBUxc2lVm+pzOMSGHXFRKXnulp5y5KeLJOKZ3HqRkT/////m0F4
echo /aYoCimPdlzA6PrCTo4HM4MhwSRSbm+AFXAdSEuz/2/0mOY7GisJq8479hAaINMR
echo rHCP/////8KnQdqDU7JNkWtsFxnj21gvV2WFlMDMQbVuEL2cP/BEFv///4HFRYSs
echo DDhKq/6bLOKCZFV030RsuXKSSd7/////75luBCLUVANcGiG2WkuHkdMG7TeeU5i8
echo zo9JTmdAnOj///9s2GoOCS49vlOwIDXizUOaKo0XpIt4Qo+CN4H////fwEJKvlhJ
echo 6n66rGgp23chRX/QR4VUBn6RyAUCL6b/////QPcVfJ5IgjSUCjPZJy1xuU9bFbHh
echo Ta2X5ILjv27kQfLS8P//tcKg2gdFnhZaHqorelw6ymbI9zIvAv///3+bwBfO+k7V
echo RKTJWdlYWrDN3DpKxye3AEWoSrUmcv////8ci4x2t4WSey7AS7U+WA62+pZ/UKx+
echo ygEtRUGG1Frn1///3+gPRGmTsRFCEd9OoJOC+zkV+MyRnC3GWHTx////9keGLR74
echo b7CyeJDF6eYYPuNAgpkGH5i958fV8H+p/78kgRVBR4jkIJpJ8RoQbzNCSX3tTICX
echo //+N/0nW3uNylCXxZz6rk060oswuZuGCp2hLse6L/////4C+SqXqtR2nWIAIT5+e
echo Gk8QuE2hFe/X/QyXrnXh+M+e///HhQGfoI5f+bVtr3Y81x8xSIHRO3HV9ieX/6E8
echo RNgWkya9V57uB3vki/YP////A9GscqPvO71Lj/vLPitBavgMHF8tdb0IS5T9b/z/
echo eDsR/qJYbIHn+b/sU07Pig4bVVHjXJ2k////W4UefglIuOJX2oBhBLif99a2WCFQ
echo TrW8mpzN//9L/4UqCULLj3udK0+gSHsE1hedPc8Z56/RXfJE////jZmnOZ8c/MxE
echo O/pvLfzRQIr8MpEcfxrRLG8o/////9Rn7q5FuSgo1pU2LtqxHf3K0UEGSphj4ugd
echo oXqaV+a8/////+q8daJEqn/FZHZ0KWN6fpw77m7tTZCSEWVyea2+z3ko/////+3Z
echo zuZOpTTeAZHVRo37uLNi5/a+Qb3LBWscKe/AKkqG/////yefK7hMktMNJyL9HnPV
echo tjiydvI9TKbBKXSAHDzCz1kV/////5ZnTmJGi/DZPx/NYbOWbxfmc+MBSLIjO2LA
echo aMC0KLMm8f///wZ4NH1GoLPQhTuT3aMQpJAop1O1T5TsBtSZjj3///+/f2a8OFci
echo JUWVniBp0llsBUg9Vs4eljJHouE3ikK0/////zC+R2sWCC4QI0ulmb25jb/R9BLh
echo v6egpNlItgLDE4Q/b////2lkk9VHkN0BckuBo+Sgymn0B3pipz2uxy+HCGP//+3/
echo jFA2LCVimBmNXkEkrE/6pgi0JOY8k1tOvsntSP3C//+IQh7lG7HU/yiRgnKCVgRH
echo oNS+tvLq013f+v+/MpVDnkpPmJlI7nM1L582GBU7OuxOhGzS+m///63JM0MzU/Pk
echo wz9D1kOJoWppBUw9clOu4kD//3/A338YEKl6DKxFksxZ7a+3e1NSF0HvNjcnHf//
echo tEycjI70zLWO/nOTdJaRMz/jOtafbPyUE3Ds4tJ/hqCQGKsfvyfdSwNQ0s/yU18M
echo 64X/pPuAxqgyPT/n/CXi/v166T/spPv/0FoxgHnZEVmcXXFCRC8Fd2/7l/WHBGIg
echo R8pe72ubuEGZkw///+2kI5D2O+lPN0qMHl5+EnkcH5bjVf//d+kG0CUfnCYf+HwV
echo fOPJkt8nR4XWcuXu//+S/7aZWhY3kJBCL0P3hZFDEShMhrW/8U8g///t/+XI6SRf
echo RZZzFkqXOA/b4+/jCgOSD/3LuEqhZP9vbP+tWYN/9o3CP8JfxZOLzvc8K//////V
echo 0XBo+Z5g4ZJHgg1IzwZJ5OxMV5rHvmO5RIAfKD+H+Lf///+YvkJorXPgrOhFpN2H
echo lYgaLCo/8b6NSBmor/AE/////47r7ZXYsxJ4lOEqREa6hp6Q3tfskX3vt1/034pG
echo trcv4L/0/8vRiPmU8JDm+Ms5Q3/XyEaW4RGdn38Jf8g/RxNx9Ajmj1id4rF1//+T
echo rabvg8B8otw9XGaGR5+XjJDDSIv/39z+YQ821xLJof+8kHLfnyo0o4jtCzRIkiv/
echo ///tiNQx9y9zTb6mA0RYQ7ItA0biOxdkge+uK6MsMZ/c/v9DmPMm7Fq++wObSYCY
echo 6cx/tQOOfE1/6S/8p8VML0+m6E3uGFAO2O5qtng9R7ifbPz/RJgVLk+xayb50/P8
echo EdMfl+xKQf////87DHKDSLnvF4zTlPs6kSlHL0uFZUS2E/uvs62O2JSCzoft///+
echo 4SuPQI5oLeN3CS8OHnl8jmdEP5fv/////3LbCEzxA5nOEplMmYYu49fViKhg7vbZ
echo yViLRYjhL5CP5v//l9df1xg5ywryQbczkqoVvOz2vWt7d/IJQ3bCiP4fEP9ZL/+k
echo 4Q8D6ZPaQ8hPhJUe1rtExf////9nQatkt45dbmSy0xIyyMnVjECzUzEYloeIl2/1
echo I7QhEv+/xf/6Rq3pzfGfBmWNGSBOKDgpSomQo5WY0r3sn93+bTOI9wT2gk+Mnr/c
echo I/WwwosP/v8FvnUles5wBU6CLSeU1nkQk4YD+7//f7I53x+jCXL1uZ9l7UOX/oQz
echo av////9jv/sckaDQxA2/TJcQ+aMp9dOSWCJzIH1S1E6r42q1G//////rCNskzH4b
echo UOxCRqISIPEuAnhvMmF85TnwK0+S9v5XFv8v/P+CLome2lCehoP4Sq0TuINyJ6+S
echo /APxKQoUSPH///+/RIddgFxgKzEpNBZJ5VdIhXV13jdRem3Qnukx////L6kbQ648
echo ZS2ejHgyO9H9TSh6eEaf7GRIOi7cPz8X+P//0oPdtGZ3SqZdxmPe1FAX5cZPJr4m
echo CpGF/7f+/x+22tGSjBfdEi1ObG5FqRMQ48ZBdpL7KhteIeO/xAswbcw1PbT54VAk
echo H///Zf0MlG9M/jwv8xCt1qtw4UGWs0w2410z/3+h1jxkxrLWJ0aDy0RCCr29GguO
echo TbD+3/o2y2dHRf6efxsXQ+35+e58E2//Bf4frtsaw39S9U+iMPYvH/cMbZLcTef2
echo ////bMBNmaevnmtqTpGAO/L78OMbEISIAKoAPlb4QA+ejNFD7hQCSsBGAQNzRcgP
echo 2Q8n/7/9TmlyQ21kG01TIFNhbnMgU2VyaWYA/+X/JyB2Mi44Mw0KQ29weWdodCAo
echo Yykg2s3d/TIwMDMgLQYxOSAnN29mOQ227dYkAUZvDG0DZW632//bbmYGbWF0aW9u
echo IGFib3U3dXMTZyDu9m/tdGhpZg1pbGl0eSwgKGFkElu3fWsuAmxwIGYVZVVueGP9
echo zbUvLmNobU+HcnRwOi8vd9ZuW7cALhlzaXQHZXQXkLPu9u9lbqdJZiB5XyBjoCCz
echo bXu7YV+EdG8ck1cKzm237WRvd3lkIGVjFHJ7F2xzzv0nbGwgYmWfdymhZUEWtm87
echo dz5otHNkYxF5a7fu97mmZnUxcNVoIIantsW+D2V4ZflEaThhcweygb1LjoYgP/D8
echo wrIARphFcnJvcmH4hUfWCmRHIQAtdmFwaTPbDV9bkmSH+0NAdGVQNGNosXD3ZXNz
echo V7NUb2sVV+DwFwtmGxURK0R1cE/ZMbcUYy4RRXg/QXNVhD1WCwBytFd0c2cb9lz8
echo V1RTUXXRIFATRuNtoUeHQcZpdmUdPO1tcNtvsVNF8ElkMyUK4LKFcqdsQyPJrum2
echo R4cDirQL1hm4a7bN9QMaB66zA21zY2P5H+tAZXpMb2FkTGlicmFTOG4Lv3FtAJt1
echo AHMAafsAgS4AbG2Z22ZsAcfAnm3hFxovy3lDYTtMR0RJUGzSsG3eXkcLZGlwU3RI
echo dGsoTLYGAA9o4o9uD4aNrRQAx0mxZx875mKGRn0T4BJFbpMAe29tZM8waXplbxtb
echo 4WzYF4tCjBxwpWL/hUZZbUhCSVRNQVAbkb1hsxtQb3NmL+NYwt6LECx5Rz3ZymYv
echo G1JjNs3/gmEZI2EAZwBlAC8AcGeNzNB1Ey4FaTkfDXvumxUfaispC33LQrYdZysV
echo I3RZAjuLOTt0WyFYyrpvI2IZcCMVfsaCaczyZyVVbmtuY+6QGo8gB1wDCyBz/wjt
echo JWQ6A2M8PjoiL1x8V1vO3a2dBCU4oFggBzIuMlpXa780eWUqSCNrA8rWKDTyoIdn
echo ckPn+DVFg2duXxdsiboneDkPenf+OwCkW+nlPFNMhjY0GNH1lhHLGyVy0tZuh9VT
echo U0xhbE5k2XONRntBdGOuVH6b6/x/bWzMr1wvOio/Ijw+fAMfhXZSt2iU8A1sUqmr
echo az5EdGBzknu8ORotdOjvN1wuXP//2G/CU1BMQVn4TiVcpBzf/U6AIGfRRqhQQKv/
echo w+ACO1FuAhS4S0GD3MDI6L1170giE5PW7DZk40Zyc2iuBGWHHT84a0h6OEpNbzEP
echo y551pSzXbw8xNiBb2MtmDyAxMUAPcsKWJR9AMTGSIftCMzJDMgaQIRkyMjZIhmTI
echo hzY2ZEiuZDYyMspeSIYyD0NkSIZkNDQ0huTKhjSHMzNAhmRIMzMZkiEZNDQ0kil7
echo IQ9DOBmSIRk4ODhosMErVHI5U4/Ww2I372hfHSxDQ9kDLLb0VF9BP3cXE4sRsGRE
echo Fz5thM1WNhcwLxfIC+QyMjIyNDYlL5A0NDR1uyFDyAB1dRAyhAx1dQwhQ8h1dXXL
echo lv2UQURQQ022D7Jls2WyE64PbNls2SQTog9ly1K2I5YPyy71siNHUxMxMJAOthBm
echo DysTMjKCSthK86PNBrvWESsX4IA+62tuTXMiVl19E0SsuyMyAO8tGxOXZrltiisM
echo FhsZLJMGazbbJ1cfo0etAQMCpA55awQP9AEH/0vsf7fFs/AHzAEw/4gBGP/0Ax8I
echo LpKhB1mhcrnd778IA34R/SJzJGKw0HB2cPfctkbtRQ0Q8W0VdEJ8AKMbxGNrB0xv
echo Z286aFDA4GDscmmzwYxd7FNsX5HQHbpBdFdupDFnwYQebGxux8Ls9haGk1BkMGl1
echo bRG2Bq4dRGV0XaIvc1OGHBi6Zy8i67ptIY95hmgrY1BtItHMtVtRcGhKPAbFiVe+
echo eGF1eAAKa+vabKzrF3M/Fh9sQ75FolFEF0toaWZ0xw61Zq4FoBNwY7Xl7W0PbnIL
echo dGFicw/3bWutNxqgMkTNUmVnaZC2eK+runYjE0ZyO5jUwhVA9ENsdjNsY1Nm6WQV
echo l29vXQ2XeOVvdb+bcmRFLvW682ALdGlt33MGWygVO6cH/j5tCdZqG6xmCGPccOAL
echo xBZ6h09njUzt7b3qXMjHZdRDWAWpSblt8//ztbeFzWcsbQ1fi3NrdIkjw0eTD3On
echo X9/te84wWRNwqm/3LHrJBjYkHK9ct1Ew5BlwzmE/G4WGhQVpcGZvCmmY4aEXmgtj
echo Um/YwJZddX8qW2che2/HD48WbQD3KLR51jOQ28HcZmv3bP9sYmUFECFYoQEFigvm
echo 49DcY2cyhwxnm7kuLhV4Y2L8dlFbqNFOHQ9ySmcRxDYOAVNBeAfW6GhvhGNpaV9A
echo Q78OgAdswHQ8bkrwpK1NsvENcA8gIZsBbQlPj3Ec5tysDmxeJAAkPWAYjX6D7faG
echo 8YIMF6MXDNhswhsXgRcMe4f3alQTUyMfY5s9JQNv7ylkx1hyuMaGFMuBZcV4Kkxb
echo sUdu/MzhSq3KNYlDOEOrCYdZB9ubNgAd9p5jB3NtfBtbcuw8eSdkPHN1YnQN6EZu
echo G2N0ZVFheML2ZHijV+RiG2sz6RzFtgRlT91gY4253mtzWTMCCnM1wOEy2oIPz/oW
echo G9AMZQUjeDc3MABwcjR2AyxzyrvWuUmtNozPlNBoaXt02CwHG2aHr9FwvPdheO87
echo 1lrUXOypjJ9j/7al+0wwwZMvp7dzCNhh7RYsZ2cGDQAPkr3ZLGkLVQvA2PbhZW9k
echo /nenc665MjTKc4R803W12mB9B2NoY0YgsAWe45uye3tn4rNgw94L5gut1gb7titC
echo eYgtByshCWUImAsTC4zBxkrOvQdgEHMI4TVssGkHZQ8fI9VAMJ4rrCtsDqsxiycH
echo 9gtwmhEYBMdz33R3ENlcRYovbkkxCFhTLSyw1BqFjH+9PiFwHGBZh2g7rgIWbD8k
echo XJ6TYLV3cJO78UzX8I3RwHNBZI9TCSAdG4dgKiv7YY5fAc7YXG9nZA9l2zcCIzA+
echo cx4AYVYEWgMO9o8X4YJDYXn1/aatwZLTFHFHeCdzRIRhBw9tDnTvvZgTLwcYtWMJ
echo TD4DtAcAd/a2SbPRb7EuT/Q1Dm72IC9j+n/XeY04YT3jVFNrZVZZBfdqKXEeozcN
echo 3m/iU1orWFBBTkRfCoMzxX73V09SRAdCSU5BUllP4k+aFG42C0dnfIdZwb8ClGMs
echo rbXTRpdjjGwanUUTXRuVYSogOCA5cKYgYNYnmpesoclPBXQDabML8bZZMm8LGmN7
echo tedorU4qFbYXLXTEe+8Mg+ML52bBsGYqwnVq5kQ7haMLOCIdBHsTYsX1+U8HQYoS
echo t0NZVrRmpbJNmQZMIYEHb2afbNLuFAR4Zzl5Y7SzV9rOYl1wLgmzA8bLBC3mw2i1
echo v8K5dapgT1JBU2nNEMjAkgtD74Ir0GbXq4B1/2NDD7QyTmwqZmaPNQ6xh5oJo0Ax
echo ZsSjR68g84PXhrVy2gdUgNOww7LSPiRrDoEN6TFnYQtEIFmE/BgnLXjLZqHfD0fH
echo y51m3ySxDwJkr0k8DTTHDS6bRbAL2h9jzs7ShNdPZAx3o5awJ9wAHwYoL5gJk69x
echo HRsGy04L7HOrC4eC0VgcZTJlXkVyXQRH1HAXP96ww0xCEwAUD9BoZ9CFX3fvksMe
echo ST5XYmwDcLOReIhjH2Iybj4l7P0QD0xDRIsYm9EI0Q9wMmSpEzZDSzYMV5RUOtOh
echo RgSHMeIyjOYMOAsUjXBXgsWYJXk8QfQhQjREn4BJbrzWDZv0Gg11hRlhQ2BGT6hT
echo oRQWbxmbnL1lw1qHNjMVEgsthTLTz2SWJR1wpRG+an8sgi2L3xrgLkYELnMtB9Ja
echo QjJqui/TWhuhma8kj2Eg3p0OlCRv0xUkWsPjBwYoZBajg81wGmUXVqJ1eKPJ8MUw
echo dwXPYT9Es6IFH6M2izHM8wtqDAvmZm12dQwhIgcRTaAzCAtpOLa9Ya2RcQvxZ3AT
echo PM1yLwdrfNhusQhuIIcZGhipmVwDcHQZXLdlF7OGNbLb781wh9ZphWsYSkbb4Bdz
echo ICIjIjHs7VArtEiB8URavRm0HBWmPCopZjDhCfVP9ipMTVLuJV1eTCDhlY9pfxkH
echo EgaYmADDAkTiNQCez3SV5GTvY18NC24A7OHQO3m/ohVyCyt8fQ0Zb3VyqS6IcJhA
echo ys8UJsRekOYbids7jMTID0IABt7bRsjBt6JSI0HsM2Yv2A8kY2N6rqEbFmJ5/2Le
echo LTTCgTHrcIrbZCRc5BrEB7cTFi65Qzs/7kF1fW+0cA7oHzGjblwEN+FtgnJ2ixCJ
echo 20B4WyBhKIdpZaUXixjrWIPsV44kdTFkoe+xXLNlPQ5HDE4cPLCv/nkTYWZUPDHs
echo xRNPNXBvJZsVazTEOQ7ZbJnhG10PHxLiSg5sHzIypmbLzvd0EVP6sLdsZFMSLyBg
echo ros3Dyh1uUMUKyRsEpcTrBahIKrLC1VCAZtQrxEbikAzTXbUFUanau0bNzogU3Vj
echo HUmvYK0EeA9vhpEghb0iI7W/YTGLci6HMWdhaWD0BPN0xy2jpgTeEidhBg3bqTe/
echo D1Vm62jWNSlY9wI6cw8MO/VCH08uLPDuQysgSSIgQlBQM0PdChfAASBQchhcRJcj
echo 0Ul5XPdNZWNzsG6wUw8+Zi0AD0/LJhFfDxNkg5aLHqKXHlc/0Z3VWwDIYRB4bWwm
echo FWx7D215xwwTHJqL23gIB5/hHalNdWnrFnNuBFqpTDrmkCcja5gU+8l0Dzss+Aph
echo RSrAKh9oYBIh7H9s9OrUDJ+XvwmAqyuaf29ym5cABKsjni9hrwQL4S4NpCMRK4tI
echo +6oRLWQPz/VjfdWzQE50glOxSaaKXUZXABtFucZehUSD7A9V0LTt1ZYRD1k6becd
echo fSFcbp9rT2JqDgBbtrJlVxwbD2HUrAFTRRnEYbG+E1JJEkwcFjQob0a2VgAsd18i
echo QTtBZGp0Va2X7D0cQNcDXCybhhZnDW3YzEAm7B9FohvZo0FvFABMO7Rqa29XGmvg
echo ElPqezSYJVDUFWXBdrJwR0xnUgtE9urA1u1ED0H7ChjuvWAwSX4cWAoAd2AAB05X
echo 295KFFuUpUpvYtFkExvsBzhSmVRPRCNBM8cWUGJCtxJGShVaEgCf+2D3aDdTbU9T
echo blZhG4B1bO9Nb04TRhl0D7IgxLZHeB9XILkWLFkPIEiidlYAgqCTPkLgWKzo4GVO
echo XEHDMwAE7Cwbcycl7FTPOCd7K8SQsewmJ29cpjFcmzcpwiFGSpgdgGA4y3sNhoRw
echo cz93mkV7godX92JQAkEX55LVF3pDpBQT9h6COX4SwnUpK8LONjBI9VVwN0dPc9SH
echo EMIANjQfE+/z/39IS0VZX0xPQ0FMX01BQ0hJTkVMTSPk8/9jG0NVUlJFTlRfVVNF
echo UgBDVUlO/r9MQVNTRVNfUk9PVFL7F/Z8L1NVR0NPTkZJRytAAx3nQ5BM3VaSOb63
echo oneOD1QeD8E2YIHIRcdfB1IsggHXkr25AEM7Q032WqESgDOKD+BBT46WIVgRMrPY
echo jAYbFkcWSK8IhGzCryrbBpsRLBUHDHPLXsAQejx0s9MsYUcjyzMQBCIEFbfCg4aD
echo /lNIqlOlmK4RPMBGpFBIVzoGdMBIRe1S/kJpOrkEetFGq1JDGujSBMdccETXRMmz
echo OYMHUyBNUGAPdHJTQ68gJgVLNmwTLg+2bMKGUjN1D3reGhgbAFPGdx9lXE1B4oCJ
echo 9NQMCtCV6HNcQz6zVlwkBos6y1yFXFJX4rHZ/KOf80CDAwP7/3/AI7ICV8XQEYor
echo AKDJJVrBAMxaOg//L/3/lQPevC/lfEaOPcRXkpHt0mRWqRSWNU+nRt7/////jbY2
echo F+Z+QAcql2QYSpeHMveb0NmP5OAtrspbLU+qRl3/////E/j9s6nONUkpN/Z8TqQb
echo qyVUYLhiCJGLVr9EtECQBob/////r+W1piCCLN9cHoRGRZciDPdAeCKa8XGpv15N
echo u0CTXpb/////cDm/vuSgmap31htPSIvHLGVMmptviP+3vzlyyU+Pogf/////yVC+
echo nG2YVM6H1mjlRJIVbaR++IPYMJ2+lKxTAkiCnPH/////PlrTR3Udm5Yzb9CBQrg3
echo fqr9IanA6q5F30q3a0uvrSNc/f//ZraqAS6PtLd/HVOiRLyzWtWhNLPcUEPFEIKB
echo l2dNRoqxMg6XXHFN9rIHhvTnAPA+B6SqyA5BAAA/AASAU0RTViy0q/7/CtuxIWZG
echo ltKuB/tUZOQBvzpcUL2jCsOcc1xWU1Idq7iVNVzqXHKxgg9WqAMOLnBkYqohiMqF
echo ASN3k1y2Jx8IA6ApQcAKCqk24CnSVRBkAQNsETTNByggIkCEjAD0AdcBzy7AYIT+
echo AwH/j4zcLAMH/4APwAAfLJfNIDkx/mG2AVbSnIwAsIDLWij5AP92AxYZufn8AH//
echo +PAAP+B9pmmabwOAhAwcpGmW5vwAP/8BDz/YWNcu/ko3yIkFjdEAOPZYAUoHVAAl
echo utmyBTcgaAcFeGA3qmYJ7wByGfcFMTZzKWNfaQmf28xdZCNwAGEDbQ85clzT/RQ1
echo TQBTG1NuNT8jvPcJGTerUOMAMpJw13UBDg//z08AS4RjIyfPHx8BAkNLY//Ig3VH
echo bCeAAIEHAB0ASgENbmSy5QDpA4FDAkMdb4ak+5MACQDqG4IHOQAKANiWspHrUMe1
echo Tg/nCyE2OjU/3QBq5C9LZe3vqQBVACuwt2EJj8PKAC6rN9a9JRVBAIRp7BtToUvZ
echo Q0Rh52NDJ411z2Yg//9Xh2KPaUM3IYzTOl84j2hfua7hZOgDb8t5LVQJxzbTsAVX
echo 4W4Ld9NEAGFjPJhp/XQVeXcLbZq6zyCDATQB7AGDVRAkUQAEogAFgEddIFjLTYWA
echo roJFFQHdS1UXwGFsqVT0VAoF27BvCRhSSkJAsADagoqugO1yeRJCUgFRCJgEz1Qk
echo AdCGVZUY8E0C2IJ0ZAomULCfjEHeQU1hc2s+NBZAd21wMXLIAUG0hAUoD9gkgCPi
echo SW84WC3YBID1JBJAW9ZuenJtVDYRMCEXQsoBAQdshBElXVRoD4BgdyRkSWTKnxXw
echo DAGckxLB7OGkHUHaxiAL6H1DbGF8r6CHgNhN00QJARuEmkEUbkDbtu1XYU1GGVPU
echo ZztQhG1WE2hscYaCW0JxDDk8ndteEb6ici5LV+6EZnCKCXwQZqYlUbhkG2fTzEwF
echo 21bUaXEY+GJvIe0NFhJGhCD3CJImJhLArLExNoowBQ1szcJjGAFBHdcJYKYANxGp
echo QlsKeLEey99yz0DwG9hfPGxvhwBHu/9BbAabYQ5Bw2ZFGSTDXAHBC5gLmPAMBJIN
echo UuEHwMjL00J5/xBrC9u7ZKFobIh3FpsFRNfwTZPCgS1jYWeV41MwZTEMB0YDafWE
echo IczcRC9FklHYC6idTGEoa1fCYdJsNX0ejiUp2UvgalyWrA07FrnDziiYnQpOUG9C
echo loWsgHc2UId2eimbpVcyI5K4jw94ABXhARJnXaR3eBBiIA8FHgGz2BIQp+Yes58i
echo S2V5EasMMZawNxvtEEIuYcveS6sNTXAC0Gm2iSIk1Vt7JelCbMM9Br5sPaQZQaOc
echo REM6y72VIRPzUUMwyfBg8TFs0WGYuWGT5UlKLBoBYXtN7+FNbLeLQNRck+9iIgV7
echo VDxCa8+E2s1mmzy7LMwCX19wAiL4vSjWJF9ha7W3fahfZkF2G/tiA+AarUcylR4R
echo 5RrPPSh0EByGk0RZ+t3kcmdzOWNtB27hwTpHWg5jB1hjcLkPGzbC/F8bCG9uumXb
echo IF86bAyRZqJwb8GPi3JsdzrttVp7eGYHiD2GBuzbSpthbWIednAnbiG2udk3Mm4V
echo CX15B5/8Gi0vaDBlbXdjc3sz5woOrRBA6sPFDBBtcHpSqnckiK3BuV/ocjO15DY7
echo ge5mWFlocls2Gxtslml6eQd0VuENJycxZtzZe+9KfJcHHl8JX7JhyZc4nyo/nIvd
echo /j8zQFlBWFACQFoVrjd7nfnOZ2kfMh5JHxZZmODakgcU7jcVD1qzlANPVU9OkGNI
echo ttYrgQutBY5nWvR1bSo7tYfWrOZps+sP0WYkrEkNaBMwMdYB12MRVDjWsgmYgxUP
echo N7gRaGBMcNVudjZPPEQRQeQBU0jEKjCd05H1OmEgeK8k+BgE7mT7YyLeqGiG7U5v
echo IWYHFFjIDnzPSWMVMA5ptm92XywjQW1NdEGgURC6Pm1PjQMiECBLgGw1B232DXIf
echo 1bsKZ0Fic39kaG4SVINga3V2a8YLcEazCpbEHv5DYKt16G8OIWmiMIyIWcwXXp/d
echo ZpMUSXMJVmlzAO2wScQllyFEP80ixRxnvsAXzJbBzF1iAX/OVnsR9yXnc0noDSQA
echo vyMRDKAT5y6AQORiFCmJ94o4azVDjHSrDYmGcmlRCnVxKJgwMLXw3MxRLB0qShRs
echo WaHKOaMJCGcHJpnJK0FQh2COjUJsSSK8ItpIaBgmY8OhgZ1/1dQlYZi92WYP3/UJ
echo eCHic0GFYdBCb3jjLFhEGiLQQQYJzL4JQcNkLodsWczwbGdJUuRtxsGSPbdTQSgd
echo 4CIKCASQhhEQYuxFLOwtcASoQnJQaBFDWMwijVVEx1mB7VsgTLRnghUkJpGkvMs5
echo LOlQEEfXW8KyWZsP+z0EyWYLzhRsWYRe4c86iSF7rbBHhTAPwCaDWULLQzGXMMZg
echo UsRHTw22jGCPgLjhFKSGR42oA25vDmWvdLpTRd44qDZjgDRTYTINCNYiGB1eeqRs
echo dpVFb8kxCt5KBswUK2KyZVonTZUrI+gUHye9IAV7OyGVJSiWMZtGg4IzEg2TV/1S
echo mlh4Ww1OnKrXcvR6B4ozeESzXLww5Qg9Zv3qsXtExSpjaddsJGNJVDpTUt7MELSl
echo G1Aes1nCFq8SCHfZksluRxFO+y/cwDb0cxIPySA2oWFD7QAbBOwKZkwBTr4j/yDV
echo uFz54AADAQsBCFogVtBnE1IJAZkKOvuo9EALApHdLPaAAAcMgAFLNnvvzT8CHjAr
echo BwbUt50lf0QvtAhw/BRGLCsM9eATAQAcFbYLhKe4Ax6DPRLQLjAArPyQ/sblbGDE
echo AiBgLtc32K+CYVlI+0r3sW5CqNFAAi4mkqZpbiecCmACTGPORZvAT18L63D9VtJ0
echo Tw5OG7xIABoA9BfeoQAAAAAAAAAJ/wAAAAAAAAAAAABgvgAAQQCNvgAQ//9X6wuQ
echo igZGiAdHAdt1B4seg+78Edty7bgBAAAAAdt1B4seg+78EdsRwAHbc+91CYseg+78
echo Edtz5DHJg+gDcg3B4AiKBkaD8P90dInFAdt1B4seg+78EdsRyQHbdQeLHoPu/BHb
echo Ecl1IEEB23UHix6D7vwR2xHJAdtz73UJix6D7vwR23Pkg8ECgf0A8///g9EBjRQv
echo g/38dg+KAkKIB0dJdffpY////5CLAoPCBIkHg8cEg+kEd/EBz+lM////Xon3uUIH
echo AACKB0cs6DwBd/eAPwZ18osHil8EZsHoCMHAEIbEKfiA6+gB8IkHg8cFiNji2Y2+
echo AHABAIsHCcB0PItfBI2EMKCoAQAB81CDxwj/llSpAQCVigdHCMB03In5V0jyrlX/
echo llipAQAJwHQHiQODwwTr4f+WaKkBAIuuXKkBAI2+APD//7sAEAAAUFRqBFNX/9WN
echo hw8CAACAIH+AYCh/WFBUUFNX/9VYYY1EJIBqADnEdfqD7IDp6mj//wAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABAAAAAAABQABAAAAOAAAgAUAAAB4AACA
echo DAAAAOgAAIAQAAAAKAEAgBgAAABoAQCAAAAAAAAAAAAEAAAAAAABAAEAAABQAACA
echo AAAAAAAAAAAEAAAAAAABAAkEAABoAAAAqHEBADQBAADkBAAAAAAAAAAAAAAAAAAA
echo BAAAAAAAAgBmAAAAmAAAgHAAAADAAACAAAAAAAAAAAAEAAAAAAABAA0EAACwAAAA
echo 3HIBAEABAADkBAAAAAAAAAAAAAAAAAAABAAAAAAAAQANBAAA2AAAABx0AQAUAQAA
echo 5AQAAAAAAAAAAAAAAAAAAAQAAAAAAAEAZwAAAAABAIAAAAAAAAAAAAQAAAAAAAEA
echo CQQAABgBAAAwdQEAFAAAAOQEAAAAAAAAAAAAAAAAAAAEAAAAAAABAAEAAABAAQCA
echo AAAAAAAAAAAEAAAAAAABAA0EAABYAQAArLEBAKgCAADkBAAAAAAAAAAAAAAAAAAA
echo BAAAAAAAAQABAAAAgAEAgAAAAAAAAAAABAAAAAAAAQAJBAAAmAEAAFi0AQBFBAAA
echo 5AQAAAAAAABEdQEAqAI0AAAAVgBTAF8AVgBFAFIAUwBJAE8ATgBfAEkATgBGAE8A
echo AAAAAL0E7/4AAAEACAACAOQAAwAIAAIA5AADAD8AAAAAAAAABAAEAAEAAAAAAAAA
echo AAAAAAAAAAAGAgAAAQBTAHQAcgBpAG4AZwBGAGkAbABlAEkAbgBmAG8AAADiAQAA
echo AQAwADQAMAA5ADAANABiADAAAAAwAAgAAQBDAG8AbQBwAGEAbgB5AE4AYQBtAGUA
echo AAAAAE4AaQByAFMAbwBmAHQAAAA2AAcAAQBGAGkAbABlAEQAZQBzAGMAcgBpAHAA
echo dABpAG8AbgAAAAAATgBpAHIAQwBtAGQAAAAAACoABQABAEYAaQBsAGUAVgBlAHIA
echo cwBpAG8AbgAAAAAAMgAuADgAMwAAAAAALgAHAAEASQBuAHQAZQByAG4AYQBsAE4A
echo YQBtAGUAAABOAGkAcgBDAG0AZAAAAAAAaAAiAAEATABlAGcAYQBsAEMAbwBwAHkA
echo cgBpAGcAaAB0AAAAQwBvAHAAeQByAGkAZwBoAHQAIACpACAAMgAwADAAMwAgAC0A
echo IAAyADAAMQA5ACAATgBpAHIAIABTAG8AZgBlAHIAAAA+AAsAAQBPAHIAaQBnAGkA
echo bgBhAGwARgBpAGwAZQBuAGEAbQBlAAAATgBpAHIAQwBtAGQALgBlAHgAZQAAAAAA
echo LgAHAAEAUAByAG8AZAB1AGMAdABOAGEAbQBlAAAAAABOAGkAcgBDAG0AZAAAAAAA
echo LgAFAAEAUAByAG8AZAB1AGMAdABWAGUAcgBzAGkAbwBuAAAAMgAuADgAMwAAAAAA
echo RAAAAAEAVgBhAHIARgBpAGwAZQBJAG4AZgBvAAAAAAAkAAQAAABUAHIAYQBuAHMA
echo bABhAHQAaQBvAG4AAAAAAAkEsATsdwEAPGFzc2VtYmx5IHhtbG5zPSJ1cm46c2No
echo ZW1hcy1taWNyb3NvZnQtY29tOmFzbS52MSIgbWFuaWZlc3RWZXJzaW9uPSIxLjAi
echo IHhtbG5zOmFzbXYzPSJ1cm46c2NoZW1hcy1taWNyb3NvZnQtY29tOmFzbS52MyI+
echo PGRlcGVuZGVuY3k+PGRlcGVuZGVudEFzc2VtYmx5Pjxhc3NlbWJseUlkZW50aXR5
echo IHR5cGU9IldpbjMyIiBuYW1lPSJNaWNyb3NvZnQuV2luZG93cy5Db21tb24tQ29u
echo dHJvbHMiIHZlcnNpb249IjYuMC4wLjAiIHByb2Nlc3NvckFyY2hpdGVjdHVyZT0i
echo WDg2IiBwdWJsaWNLZXlUb2tlbj0iNjU5NWI2NDE0NGNjZjFkZiIgbGFuZ3VhZ2U9
echo IioiPjwvYXNzZW1ibHlJZGVudGl0eT48L2RlcGVuZGVudEFzc2VtYmx5PjwvZGVw
echo ZW5kZW5jeT48YXNtdjM6YXBwbGljYXRpb24+DQogICAgPGFzbXYzOndpbmRvd3NT
echo ZXR0aW5ncyB4bWxucz0iaHR0cDovL3NjaGVtYXMubWljcm9zb2Z0LmNvbS9TTUkv
echo MjAwNS9XaW5kb3dzU2V0dGluZ3MiPg0KICAgICAgPGRwaUF3YXJlPnRydWU8L2Rw
echo aUF3YXJlPg0KICAgIDwvYXNtdjM6d2luZG93c1NldHRpbmdzPg0KICA8L2FzbXYz
echo OmFwcGxpY2F0aW9uPjxjb21wYXRpYmlsaXR5IHhtbG5zPSJ1cm46c2NoZW1hcy1t
echo aWNyb3NvZnQtY29tOmNvbXBhdGliaWxpdHkudjEiPiANCgk8YXBwbGljYXRpb24+
echo IA0KCQkgDQoJCTxzdXBwb3J0ZWRPUyBJZD0iezhlMGY3YTEyLWJmYjMtNGZlOC1i
echo OWE1LTQ4ZmQ1MGExNWE5YX0iPjwvc3VwcG9ydGVkT1M+DQoJCQ0KCQk8c3VwcG9y
echo dGVkT1MgSWQ9InsxZjY3NmM3Ni04MGUxLTQyMzktOTViYi04M2QwZjZkMGRhNzh9
echo Ij48L3N1cHBvcnRlZE9TPg0KCQkNCgkJPHN1cHBvcnRlZE9TIElkPSJ7ZTIwMTE0
echo NTctMTU0Ni00M2M1LWE1ZmUtMDA4ZGVlZTNkM2YwfSI+PC9zdXBwb3J0ZWRPUz4g
echo DQoJCQ0KCQk8c3VwcG9ydGVkT1MgSWQ9InszNTEzOGI5YS01ZDk2LTRmYmQtOGUy
echo ZC1hMjQ0MDIyNWY5M2F9Ij48L3N1cHBvcnRlZE9TPg0KCQkNCgkJPHN1cHBvcnRl
echo ZE9TIElkPSJ7NGEyZjI4ZTMtNTNiOS00NDQxLWJhOWMtZDY5ZDRhNGE2ZTM4fSI+
echo PC9zdXBwb3J0ZWRPUz4NCgk8L2FwcGxpY2F0aW9uPiANCjwvY29tcGF0aWJpbGl0
echo eT48L2Fzc2VtYmx5PlBBRAAAAAAAAAAAAAAAAKi5AQBUuQEAAAAAAAAAAAAAAAAA
echo tbkBAHC5AQAAAAAAAAAAAAAAAADCuQEAeLkBAAAAAAAAAAAAAAAAAMy5AQCAuQEA
echo AAAAAAAAAAAAAAAA17kBAIi5AQAAAAAAAAAAAAAAAADhuQEAkLkBAAAAAAAAAAAA
echo AAAAAO25AQCYuQEAAAAAAAAAAAAAAAAA+LkBAKC5AQAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAK6AQAQugEAILoBADC6AQA+ugEATLoBAAAAAABaugEAAAAAAGi6AQAAAAAA
echo cLoBAAAAAAB2ugEAAAAAAIS6AQAAAAAAlLoBAAAAAACcugEAAAAAAEtFUk5FTDMy
echo LkRMTABBRFZBUEkzMi5kbGwAR0RJMzIuZGxsAG1zdmNydC5kbGwAb2xlMzIuZGxs
echo AFNIRUxMMzIuZGxsAFVTRVIzMi5kbGwAV0lOTU0uZGxsAAAATG9hZExpYnJhcnlB
echo AABHZXRQcm9jQWRkcmVzcwAAVmlydHVhbFByb3RlY3QAAFZpcnR1YWxBbGxvYwAA
echo VmlydHVhbEZyZWUAAABFeGl0UHJvY2VzcwAAAFJlZ0Nsb3NlS2V5AAAAQml0Qmx0
echo AABleGl0AABDb0luaXRpYWxpemUAAFNoZWxsRXhlY3V0ZUEAAABHZXREQwAAAG1p
echo eGVyT3BlbgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
echo AAAAAAAAAAAAAAAAAAAAAA==
)>"%~dp0bin\nircmd.b64"
pushd "%~dp0bin"
certutil -f -decode nircmd.b64 nircmd.exe >nul 2>nul
del /f /q nircmd.b64 >nul 2>nul
popd
goto :eof

:eof
