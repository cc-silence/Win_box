@echo off
chcp 936 >nul
::版本:03
setlocal EnableDelayedExpansion
set "POWERSHELL=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
set "FW_HELPER=%~dp0WinBoxGPO防火墙.ps1"
set "FW_RESULT=%TEMP%\winbox-v2rayn-fw.txt"
set "FW_LOG=%TEMP%\winbox-v2rayn-fw.log"
set "FW_LOG_RAW=%TEMP%\winbox-v2rayn-fw.raw.log"
set "UPDATE_FAILED=0"

if /I "%~1"=="--self-test" goto :self_test

:: 1. 初始化窗口
title v2rayN 更新脚本 & color 0A
mode con: cols=60 lines=28

:: 2. 获取当月资源目录中的压缩包
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\v2rayN-windows*.zip" "%userprofile%\Desktop\" /R /Y >nul 2>nul

cd /D "%userprofile%\Desktop"

echo.
echo 正在更新v2rayN软件，请稍后...
echo.

:: 3. 检查桌面是否存在压缩包
if not exist "v2rayN*.zip" (
    echo [错误] 桌面上没有可更新的v2rayN压缩包。
    echo 请将v2rayN压缩包复制到桌面上再更新操作...
    timeout /T 5 >nul
    goto :EOF
)

:: 4. 检查并提示关闭相关进程
set "Process1=v2rayN.exe"
set "Process2=EnableLoopback.exe"
call :CheckAndKill "%Process1%"
call :CheckAndKill "%Process2%"

:: 5. 备份旧的配置文件
if exist "C:\Software\v2rayN\guiConfigs" (
    echo 正在备份原来的配置文件...
    xcopy "C:\Software\v2rayN\guiConfigs" "C:\Software\v2rayN_guiConfigs_Backup\" /E /R /Y >nul 2>nul
)

:: 6. 删除旧程序目录
if exist "C:\Software\v2rayN\" (
    echo 正在清理旧版本文件..
    rd /S /Q "C:\Software\v2rayN\" >nul 2>nul
)

:: 7. 解压新版本
echo 正在解压新版本...
"C:\Program Files\7-Zip\7z.exe" x -y "v2rayN*.zip" -O"C:\Software\" >nul
ren "C:\software\v2rayN-windows-64" v2rayN >nul 2>nul
ren "C:\software\v2rayN-32" v2rayN >nul 2>nul
:: del /q "C:\software\v2rayN\bin\EnableLoopback.exe" >nul 2>nul

:: 8. 恢复原有配置文件
if exist "C:\Software\v2rayN_guiConfigs_Backup" (
    echo 正在还原原有配置文件...
    :: 先删除新解压出来的空白配置目录，避免合并。
    if exist "C:\Software\v2rayN\guiConfigs" rd /S /Q "C:\Software\v2rayN\guiConfigs" >nul
    xcopy "C:\Software\v2rayN_guiConfigs_Backup" "C:\Software\v2rayN\guiConfigs\" /E /R /Y >nul 2>nul
    rd /S /Q "C:\Software\v2rayN_guiConfigs_Backup" >nul 2>nul
)

:: 9. 更新成功后为三个程序创建 gpedit 可见的持久防火墙规则
if not exist "C:\software\v2rayN\v2rayN.exe" (
    echo [错误] 未找到 v2rayN.exe，无法配置防火墙。
    set "UPDATE_FAILED=1"
) else if not exist "C:\software\v2rayN\bin\sing_box\sing-box.exe" (
    echo [错误] 未找到 sing-box.exe，无法配置防火墙。
    set "UPDATE_FAILED=1"
) else if not exist "C:\software\v2rayN\bin\xray\xray.exe" (
    echo [错误] 未找到 xray.exe，无法配置防火墙。
    set "UPDATE_FAILED=1"
) else (
    call :configure_firewall
    if errorlevel 1 set "UPDATE_FAILED=1"
)
if "%UPDATE_FAILED%"=="1" goto :update_failed

:: 10. 成功后清理压缩包并退出
echo.
if exist "%FW_RESULT%" del /F /Q "%FW_RESULT%" >nul 2>nul
if exist "%FW_LOG%" del /F /Q "%FW_LOG%" >nul 2>nul
if exist "%FW_LOG_RAW%" del /F /Q "%FW_LOG_RAW%" >nul 2>nul
del /Q v2rayN*.zip
echo v2rayN 已更新完成......5秒后自动退出
echo.
timeout /T 5
exit /B 0

:: ================= 防火墙配置子程序 =================
:configure_firewall
if not exist "%FW_HELPER%" (
    echo [错误] 防火墙辅助脚本缺失：%FW_HELPER%
    exit /B 1
)
if exist "%FW_RESULT%" del /F /Q "%FW_RESULT%" >nul 2>nul
if exist "%FW_LOG%" del /F /Q "%FW_LOG%" >nul 2>nul
if exist "%FW_LOG_RAW%" del /F /Q "%FW_LOG_RAW%" >nul 2>nul
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%FW_HELPER%" -Elevate -FullPathRuleNames -ResultPath "%FW_RESULT%" -RuleGroup "WinBox v2rayN Updater" -ProgramPathText "C:\software\v2rayN\v2rayN.exe|C:\software\v2rayN\bin\sing_box\sing-box.exe|C:\software\v2rayN\bin\xray\xray.exe" > "%FW_LOG_RAW%" 2>&1
set "FW_EXIT=!ERRORLEVEL!"
call :normalize_firewall_log
if not "!FW_EXIT!"=="0" (
    echo [错误] 防火墙规则创建失败。
    echo 请查看日志：%FW_LOG%
    if exist "%FW_RESULT%" echo 结果文件：%FW_RESULT%
    exit /B 1
)
if not exist "%FW_RESULT%" (
    echo [错误] 防火墙脚本未生成结果文件。
    echo 请查看日志：%FW_LOG%
    exit /B 1
)
findstr /X /C:"OK" "%FW_RESULT%" >nul 2>nul
if errorlevel 1 (
    echo [错误] 防火墙脚本返回失败结果。
    echo 结果文件：%FW_RESULT%
    echo 请查看日志：%FW_LOG%
    exit /B 1
)
echo 已为 v2rayN 创建 gpedit 可见的出站允许规则。
exit /B 0

:: PowerShell 控制台输出为 CP936；失败日志统一转换为带 BOM 的 UTF-8，防止编辑器显示乱码。
:normalize_firewall_log
if not exist "%FW_LOG_RAW%" exit /B 0
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -Command "$bytes=[IO.File]::ReadAllBytes($env:FW_LOG_RAW); $text=[Text.Encoding]::GetEncoding(936).GetString($bytes); [IO.File]::WriteAllText($env:FW_LOG,$text,[Text.UTF8Encoding]::new($true))" >nul 2>nul
if errorlevel 1 (
    move /Y "%FW_LOG_RAW%" "%FW_LOG%" >nul 2>nul
    exit /B 1
)
del /F /Q "%FW_LOG_RAW%" >nul 2>nul
exit /B 0

:: 自检只验证 helper 参数和日志编码，不更新程序、不申请 UAC、不修改防火墙。
:self_test
if not exist "%FW_HELPER%" (
    echo SELF_TEST_FAIL: missing firewall helper
    exit /B 1
)
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%FW_HELPER%" -SelfTest -FullPathRuleNames -ResultPath "%FW_RESULT%" -RuleGroup "WinBox v2rayN Updater" -ProgramPathText "C:\software\v2rayN\v2rayN.exe|C:\software\v2rayN\bin\sing_box\sing-box.exe|C:\software\v2rayN\bin\xray\xray.exe" >nul 2>&1
if errorlevel 1 (
    echo SELF_TEST_FAIL: firewall helper parameters
    exit /B 1
)
set "FW_LOG=%TEMP%\winbox-v2rayn-self-test.log"
set "FW_LOG_RAW=%TEMP%\winbox-v2rayn-self-test.raw.log"
if exist "%FW_LOG%" del /F /Q "%FW_LOG%" >nul 2>nul
>"%FW_LOG_RAW%" echo 防火墙日志编码测试
call :normalize_firewall_log
if errorlevel 1 (
    echo SELF_TEST_FAIL: log conversion
    exit /B 1
)
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -Command "$bytes=[IO.File]::ReadAllBytes($env:FW_LOG); if ($bytes.Length -lt 3 -or $bytes[0] -ne 239 -or $bytes[1] -ne 187 -or $bytes[2] -ne 191) { exit 1 }; if (-not ([IO.File]::ReadAllText($env:FW_LOG,[Text.Encoding]::UTF8).Contains('防火墙日志编码测试'))) { exit 1 }" >nul 2>&1
set "SELF_TEST_EXIT=!ERRORLEVEL!"
if exist "%FW_LOG%" del /F /Q "%FW_LOG%" >nul 2>nul
if exist "%FW_LOG_RAW%" del /F /Q "%FW_LOG_RAW%" >nul 2>nul
if not "!SELF_TEST_EXIT!"=="0" (
    echo SELF_TEST_FAIL: utf8 log verification
    exit /B 1
)
echo SELF_TEST_OK
exit /B 0

:: ================= 更新失败处理 =================
:update_failed
echo.
echo v2rayN 更新未完全成功。
echo 已更新的程序文件不会回滚；源压缩包已保留。
echo 源压缩包：%userprofile%\Desktop\v2rayN-windows*.zip
if exist "%FW_LOG%" echo 防火墙日志：%FW_LOG%
if exist "%FW_RESULT%" echo 防火墙结果：%FW_RESULT%
echo.
timeout /T 10
exit /B 1

:: ================= 进程检查子程序 =================
:CheckAndKill
tasklist | find /I "%~1" >nul
if %ERRORLEVEL% EQU 0 (
    echo.
    echo [提示] 检测到 %~1 正在运行。
    echo 请手动关闭程序和托盘中的程序图标，然后按任意键继续...
    pause >nul
    cls
    goto :CheckAndKill
)
goto :EOF
