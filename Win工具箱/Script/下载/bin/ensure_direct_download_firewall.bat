@echo off
chcp 936 >nul
setlocal EnableExtensions EnableDelayedExpansion

:: 用途：为随包 curl.exe 创建直接下载防火墙规则（出站 TCP 80/443 + DNS UDP 53）。
:: 依据系统策略：
::   1. 普通系统：写入本地防火墙规则（netsh）。
::   2. GPO 锁定系统（AllowLocalPolicyMerge=0 时）：通过 IGroupPolicyObject 写入
::      LocalGPO 源（Registry.pol），规则可在组策略编辑器看到，gpupdate 后立即生效。
:: 调用：--elevated 以管理员权限执行（打开工具箱时），--cleanup 删除规则（关闭工具箱时），
:: --check 仅检查规则是否存在（0 存在，1 缺失），--self-test 返回脚本自检。
:: 路径始终使用 %~dp0 定位 curl.exe，移动脚本目录后可正常工作。

set "RULE_NAME=WinToolbox Direct - Bundled curl"
set "DNS_RULE_NAME=WinToolbox Direct - DNS"
set "CURL_PATH=%~dp0curl\curl.exe"
set "GPO_HELPER=%~dp0..\..\更新\WinBoxGPO防火墙.ps1"
set "GPO_RESULT=%TEMP%\wintoolbox_direct_gpo_result.txt"
set "POWERSHELL=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
set "WATCH_PID="
if /i "%~2"=="--watch" set "WATCH_PID=%~3"

if /i "%~1"=="--self-test" (
    echo SELF_TEST_OK=%CURL_PATH%
    exit /b 0
)

if /i "%~1"=="--cleanup" (
    fltmc >nul 2>nul
    if errorlevel 1 exit /b 5
    call :detect_gpo_lock
    if errorlevel 1 goto :cleanup_local
    call :cleanup_gpo_rules
    exit /b %errorlevel%
:cleanup_local
    netsh advfirewall firewall delete rule name="%RULE_NAME%" >nul 2>nul
    netsh advfirewall firewall delete rule name="%DNS_RULE_NAME%" >nul 2>nul
    exit /b %errorlevel%
)

if not exist "%CURL_PATH%" (
    echo [WinToolbox] curl.exe not found: %CURL_PATH%
    exit /b 2
)

if /i "%~1"=="--check" (
    call :detect_gpo_lock
    if errorlevel 1 goto :check_local
    call :rule_matches_gpo
    if errorlevel 1 exit /b 1
    exit /b 0
:check_local
    call :rule_matches_local
    if errorlevel 1 exit /b 1
    exit /b 0
)

call :detect_gpo_lock
if errorlevel 1 goto :need_local
goto :need_gpo

:need_gpo
if /i "%~1"=="--elevated" goto :apply_gpo_rule
call :rule_matches_gpo
if errorlevel 1 goto :need_gpo_rules
if /i "%~1"=="--elevated" (
    call :ensure_ipsec_ports
    if errorlevel 1 exit /b 3
    exit /b 0
)
exit /b 0

:need_gpo_rules
if /i "%~1"=="--elevated" (
    fltmc >nul 2>nul
    if errorlevel 1 (
        echo [WinToolbox] Not running as admin, cannot create firewall rules.
        exit /b 5
    )
    goto :apply_gpo_rule
)
call :uac_elevate
exit /b %errorlevel%

:need_local
if /i "%~1"=="--elevated" goto :apply_local
call :rule_matches_local
if errorlevel 1 goto :need_local_rules
if /i "%~1"=="--elevated" (
    call :ensure_ipsec_ports
    if errorlevel 1 exit /b 3
    exit /b 0
)
exit /b 0

:need_local_rules
if /i "%~1"=="--elevated" (
    fltmc >nul 2>nul
    if errorlevel 1 (
        echo [WinToolbox] Not running as admin, cannot create firewall rules.
        exit /b 5
    )
    goto :apply_local
)
call :uac_elevate
exit /b %errorlevel%

:: GPO 锁定系统：通过 LocalGPO helper 写入 Registry.pol，确保 gpedit 可见，gpupdate 后立即生效。
:apply_gpo_rule
fltmc >nul 2>nul
if errorlevel 1 (
    echo [WinToolbox] Not running as admin, cannot create firewall rules.
    exit /b 5
)
if not exist "%GPO_HELPER%" (
    echo [WinToolbox] LocalGPO helper not found: %GPO_HELPER%
    exit /b 3
)
if exist "%GPO_RESULT%" del /f /q "%GPO_RESULT%" >nul 2>nul
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%GPO_HELPER%" -DirectDownload -ResultPath "%GPO_RESULT%" -ProgramPath "%CURL_PATH%" >nul 2>nul
if errorlevel 1 exit /b 3
findstr /x /c:"OK" "%GPO_RESULT%" >nul 2>nul
if errorlevel 1 (
    echo [WinToolbox] LocalGPO firewall rules created but verification failed.
    exit /b 4
)
call :ensure_ipsec_ports
if errorlevel 1 exit /b 3
if defined WATCH_PID call :watch_and_cleanup
exit /b 0

:: 普通系统：写入本地防火墙规则。
:apply_local
netsh advfirewall firewall delete rule name="%RULE_NAME%" >nul 2>nul
netsh advfirewall firewall add rule name="%RULE_NAME%" description="WinToolbox direct-download bundled curl rule" dir=out action=allow program="%CURL_PATH%" protocol=TCP remoteport=80,443 profile=any enable=yes >nul
if errorlevel 1 (
    echo [WinToolbox] Failed to create curl firewall rule. Run as admin and check firewall settings.
    exit /b 3
)
netsh advfirewall firewall delete rule name="%DNS_RULE_NAME%" >nul 2>nul
netsh advfirewall firewall add rule name="%DNS_RULE_NAME%" description="WinToolbox direct-download DNS resolution rule" dir=out action=allow service=Dnscache protocol=UDP remoteport=53 profile=any enable=yes >nul
if errorlevel 1 (
    echo [WinToolbox] Failed to create DNS firewall rule. Run as admin and check firewall settings.
    exit /b 3
)
call :ensure_ipsec_ports
if errorlevel 1 exit /b 3
call :rule_matches_local
if errorlevel 1 (
    echo [WinToolbox] Local firewall rules created but verification failed.
    exit /b 4
)
if defined WATCH_PID call :watch_and_cleanup
exit /b 0

:: 检测 GPO 是否锁定本地策略：任一配置的 AllowLocalPolicyMerge=0 即锁定，返回 0。
:detect_gpo_lock
for %%P in (DomainProfile PrivateProfile PublicProfile) do (
    reg query "HKLM\SOFTWARE\Policies\Microsoft\WindowsFirewall\%%P" /v AllowLocalPolicyMerge 2>nul | findstr /i "0x0" >nul
    if not errorlevel 1 exit /b 0
)
exit /b 1

:: 检查 LocalGPO 规则是否已应用（普通权限可读 Registry.pol，不触发 UAC）。
:rule_matches_gpo
if not exist "%GPO_HELPER%" exit /b 1
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%GPO_HELPER%" -Check -DirectDownload -ProgramPath "%CURL_PATH%" >nul 2>nul
exit /b %errorlevel%

:: 删除 LocalGPO 里的 WinToolbox 直连规则。
:cleanup_gpo_rules
if not exist "%GPO_HELPER%" exit /b 3
if exist "%GPO_RESULT%" del /f /q "%GPO_RESULT%" >nul 2>nul
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%GPO_HELPER%" -Remove -DirectDownload -ResultPath "%GPO_RESULT%" -ProgramPath "%CURL_PATH%" >nul 2>nul
exit /b %errorlevel%

:: 检查本地规则是否存在（netsh 可能返回已失效规则，这里只匹配稳定名称）。
:rule_matches_local
netsh advfirewall firewall show rule name="%RULE_NAME%" 2>nul | findstr /i /c:"%RULE_NAME%" >nul
if errorlevel 1 exit /b 1
netsh advfirewall firewall show rule name="%DNS_RULE_NAME%" 2>nul | findstr /i /c:"%DNS_RULE_NAME%" >nul
if errorlevel 1 exit /b 1
exit /b 0

:: --watch 模式：等待 HTA 进程退出后自动清理规则。
:watch_and_cleanup
:wait_for_hta_exit
tasklist /fi "PID eq %WATCH_PID%" /nh 2>nul | findstr /r /c:"[0-9]" >nul
if not errorlevel 1 (
    timeout /t 2 /nobreak >nul
    goto :wait_for_hta_exit
)
call :detect_gpo_lock
if errorlevel 1 goto :watch_cleanup_local
call :cleanup_gpo_rules
goto :watch_finish
:watch_cleanup_local
netsh advfirewall firewall delete rule name="%RULE_NAME%" >nul 2>nul
netsh advfirewall firewall delete rule name="%DNS_RULE_NAME%" >nul 2>nul
:watch_finish
exit /b 0

:: 通过 VBScript ShellExecute 请求管理员权限，然后以 --elevated 参数重新执行本脚本。
:uac_elevate
set "VBS_FILE=%TEMP%\wintoolbox_firewall_uac_%RANDOM%.vbs"
if exist "%VBS_FILE%" del /f /q "%VBS_FILE%" >nul 2>nul
> "%VBS_FILE%" echo Set Shell = CreateObject("Shell.Application")
>> "%VBS_FILE%" echo Shell.ShellExecute "cmd.exe", "/d /s /c call ""%~f0"" --elevated", "", "runas", 1
cscript.exe //nologo "%VBS_FILE%" >nul 2>nul
set "VBS_EXIT=%errorlevel%"
del /f /q "%VBS_FILE%" >nul 2>nul
if "%VBS_EXIT%"=="0" (
    exit /b 0
)
echo [WinToolbox] Failed to request administrator elevation.
exit /b 5
