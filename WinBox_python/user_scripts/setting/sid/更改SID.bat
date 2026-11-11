:版本:01
@echo off
color 0f
for /f "usebackq delims=" %%D in (`powershell.exe -NoProfile -Command "[Environment]::GetFolderPath('Desktop')"`) do set "sid_desktop=%%D"
if not defined sid_desktop set "sid_desktop=%USERPROFILE%\Desktop"
set "sid_log=%sid_desktop%\WinBox-SID-diagnostic.log"
>>"%sid_log%" echo. 
>>"%sid_log%" echo [%date% %time%] [startup] Script=%~f0
>>"%sid_log%" echo [%date% %time%] [startup] User=%USERNAME% Architecture=%PROCESSOR_ARCHITECTURE% NativeArchitecture=%PROCESSOR_ARCHITEW6432%
echo 日志文件："%sid_log%"
REM title 更改系统SID
set pth=%~dp0
pushd %pth%

:: 添加检测管理员权限变量并检测
set "file=%temp%\adm.%RANDOM%.vbs"
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
	(echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "%~1", "", "runas", 1)>"%file%"
	start "" /WAIT "%file%"
	del "%file%" >nul 2>&1
	exit /b
)

set "sid_ps=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "sid_ps=%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe"

if /i "%~1"=="--resume" (
    if not exist C:\dt.txt (
        >>"%sid_log%" echo [%date% %time%] [state] Recovery requested but C:\dt.txt is missing.
        echo Cannot recover: C:\dt.txt is missing.
        echo 日志文件："%sid_log%"
        pause
        exit /b 1
    )
    >>"%sid_log%" echo [%date% %time%] [state] Automatic recovery requested.
    goto :check
)
if not exist C:\dt.txt goto :new_sid_change
call :clear_previous_state
if errorlevel 1 (
    echo 无法处理上次的记录，本次操作已停止。
    echo 日志："%sid_log%"
    pause
    exit /b 1
)
:new_sid_change
"%sid_ps%" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0sid_completion.ps1" -Mode Capture >>"%sid_log%" 2>&1
if errorlevel 1 (
    echo 无法记录修改前的机器 SID，已停止操作，Protect 内容未删除。
    echo 详细信息请看桌面日志。
    pause
    exit /b 1
)
echo 正在检查并尝试临时关闭 Defender 实时保护……
"%sid_ps%" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0defender_guard.ps1" -Mode Prepare >>"%sid_log%" 2>&1
if errorlevel 1 (
    "%sid_ps%" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0sid_completion.ps1" -Mode Failed >>"%sid_log%" 2>&1
    echo 未能自动关闭 Defender，本次尚未开始修改 SID。
    echo 请检查 Windows 安全中心的防篡改保护或管理策略，详情见桌面日志。
    pause
    exit /b 1
)
>>"%sid_log%" echo [%date% %time%] [state] Starting new SID change.

::保存当前系统日期
for /f "tokens=1-3 delims=/ " %%d in ('date /T') do echo %%d/%%e/%%f >C:\dt.txt
>>"%sid_log%" echo [%date% %time%] [date-save] write-exit=%errorlevel%
>>"%sid_log%" type C:\dt.txt 2>&1
::修改系统时间
for /f "tokens=1-2 delims=/ " %%i in ('date /T') do set "setDate=%%i/%%j"
if not "%setDate%"=="2026/11" date 2026/11/11
>>"%sid_log%" echo [%date% %time%] [date-set] date-prefix-before=%setDate% current-date=%date%
::设置下个阶段开机启动
reg add HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v next /t REG_SZ /d "\"%~f0\" --resume" /f >nul 2>nul
set "sid_registration_exit=%errorlevel%"
>>"%sid_log%" echo [%date% %time%] [startup-registration] exit=%sid_registration_exit%
::调用sid修改工具开始修改
if %PROCESSOR_ARCHITECTURE% == AMD64 (
>>"%sid_log%" echo [%date% %time%] [sid-tool] BEGIN sidchg64-3.0n.exe
"%~dp0sidchg64-3.0n.exe" /KEY:77JAY-XcFJv-2OiLw-1v /F /R >>"%sid_log%" 2>&1
call :sid_tool_result
) else (
>>"%sid_log%" echo [%date% %time%] [sid-tool] BEGIN sidchg-3.0n.exe
"%~dp0sidchg-3.0n.exe" /KEY:77JAY-XcFJv-2OiLw-1v /F /R >>"%sid_log%" 2>&1
call :sid_tool_result
)

exit

:clear_previous_state
set "sid_process_list=%TEMP%\WinBox-SID-process-%RANDOM%-%RANDOM%.tmp"
tasklist /fo csv /nh >"%sid_process_list%" 2>>"%sid_log%"
if errorlevel 1 (
    del /q "%sid_process_list%" >nul 2>&1
    echo 无法检查修改工具是否正在运行。
    exit /b 1
)
findstr /i /c:"sidchg" "%sid_process_list%" >nul
if not errorlevel 1 (
    del /q "%sid_process_list%" >nul 2>&1
    echo 修改工具正在运行，请等待完成。
    exit /b 1
)
del /q "%sid_process_list%" >nul 2>&1
set "sid_old_dir=%TEMP%\WinBox-SID-previous-%RANDOM%-%RANDOM%"
mkdir "%sid_old_dir%" >nul 2>&1
if errorlevel 1 exit /b 1
copy /b /y C:\dt.txt "%sid_old_dir%\dt.txt" >nul 2>&1
if errorlevel 1 exit /b 1
fc /b C:\dt.txt "%sid_old_dir%\dt.txt" >nul 2>&1
if errorlevel 1 exit /b 1
if exist C:\showSid.txt (
    copy /b /y C:\showSid.txt "%sid_old_dir%\showSid.txt" >nul 2>&1
    if errorlevel 1 exit /b 1
    fc /b C:\showSid.txt "%sid_old_dir%\showSid.txt" >nul 2>&1
    if errorlevel 1 exit /b 1
)
>>"%sid_log%" echo [%date% %time%] [cleanup] Backup=%sid_old_dir%
del /q C:\dt.txt >nul 2>&1
if exist C:\dt.txt exit /b 1
if exist C:\showSid.txt del /q C:\showSid.txt >nul 2>&1
if exist C:\showSid.txt exit /b 1
echo 已处理上次的记录，正在开始本次操作。
exit /b 0

:sid_tool_result
set "sid_tool_exit=%errorlevel%"
>>"%sid_log%" echo [%date% %time%] [sid-tool] ExitCode=%sid_tool_exit%
if "%sid_tool_exit%"=="0" exit /b 0
"%sid_ps%" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0sid_completion.ps1" -Mode Failed >>"%sid_log%" 2>&1
call :restore_defender
set "sid_cleanup_failed=0"
if "%sid_registration_exit%"=="0" (
    reg delete HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v next /f >>"%sid_log%" 2>&1
    if errorlevel 1 (
        set "sid_cleanup_failed=1"
        echo 未能取消登录后的自动检查，请先不要重启。
        >>"%sid_log%" echo [%date% %time%] [startup-registration] Removal failed.
    ) else (
        >>"%sid_log%" echo [%date% %time%] [startup-registration] Removed after tool failure.
    )
)
if exist C:\dt.txt for /f "usebackq delims=" %%D in ("C:\dt.txt") do call :restore_failed_date "%%D"
if "%sid_cleanup_failed%"=="1" goto :tool_failure_pause
if "%sid_tool_exit%"=="20" (
    echo 工具需要先重启电脑，完成 UCPD 驱动的停止。
    echo 本次尚未开始修改 SID。
    echo 请手动重启，重启后请手动再次运行脚本。
) else if "%sid_tool_exit%"=="16" (
    echo 检测到杀毒软件的实时保护仍然开启。
    echo 修改工具已停止，请先关闭杀毒软件。
    echo 详细信息已保存到桌面日志。
) else (
    echo 修改工具未成功运行，错误码：%sid_tool_exit%
)
:tool_failure_pause
echo 日志文件："%sid_log%"
pause
exit /b %sid_tool_exit%

:restore_defender
"%sid_ps%" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0defender_guard.ps1" -Mode Restore >>"%sid_log%" 2>&1
if errorlevel 1 (
    echo Defender 实时保护未能确认恢复，请手动检查 Windows 安全中心。
    echo 恢复任务已保留，详情见桌面日志。
    exit /b 1
)
exit /b 0

:restore_failed_date
date %~1 >>"%sid_log%" 2>&1
if errorlevel 1 (
    echo 无法恢复之前的系统日期，请检查桌面日志。
    >>"%sid_log%" echo [%date% %time%] [date-restore] Failed; original date retained in C:\dt.txt.
) else (
    >>"%sid_log%" echo [%date% %time%] [date-restore] Date command completed.
)
exit /b

:check
call :restore_defender
color 0f
:: 还原到当前日期
for /f %%d in ('type C:\dt.txt') do date %%d >nul
>>"%sid_log%" echo [%date% %time%] [date-restore] current-date=%date% (verify against saved date)
"%sid_ps%" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0sid_completion.ps1" -Mode Complete >>"%sid_log%" 2>&1
if errorlevel 1 (
    echo 未能确认机器 SID 已成功改变，或旧目录清理未完成。
    echo 未通过核验时不会删除 Protect；详细信息请看桌面日志。
    pause
    exit /b 1
)
echo 已确认机器 SID 改变，修改前的 Protect 旧目录已清理。

:: 提示
echo MSgBox "  SID 已改变，Protect 旧目录已清理。点【确定】结束。", vbOKOnly+vbInformation, "修改结果" >%temp%\info.vbs
start "" /wait "%temp%\info.vbs"
del /f %temp%\info.vbs >nul


:: 在注册表中取消自动登陆
reg add "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" /v AutoAdminLogon /d 0 /f >nul 2>nul
reg delete "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" /v DefaultUserName /f >nul 2>nul
reg delete "HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon" /v DefaultPassword /f >nul 2>nul
reg add HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System /v EnableLUA /t REG_DWORD /d 0x1 /f >nul 2>nul
reg delete HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Run /v next /f >nul 2>nul

:: 清理不需要的文件
cd /d %userprofile%
if exist C:\showSid.txt del /f /q C:\showSid.txt >nul 2>nul
if exist C:\dt.txt del /f /q C:\dt.txt >nul 2>nul
exit

