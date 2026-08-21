::版本:02
@ECHO OFF
SETLOCAL ENABLEDELAYEDEXPANSION
set "POWERSHELL=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
set "FW_HELPER=%~dp0WinBoxGPO防火墙.ps1"
set "FW_RESULT=%TEMP%\winbox-throne-fw.txt"
set "FW_LOG=%TEMP%\winbox-throne-fw.log"
set "UPDATE_FAILED=0"

:: 1. 初始话界面
TITLE Throne 软件更新脚本 & COLOR 0A
MODE CON: COLS=60 LINES=28

:: 2. 获取并尝试从下载目录复制最新压缩包
SET date0=%date:~5,2%%date:~8,2%
XCOPY "%userprofile%\Downloads\软件下载%date0%\Throne*.zip" "%userprofile%\Desktop\" /R /Y >NUL 2>NUL

CD /D "%userprofile%\Desktop"

ECHO.
ECHO 正在更新Throne软件，请稍后...
ECHO.

:: 3. 请检查桌面是否存在压缩包
IF NOT EXIST "Throne*.zip" (
    ECHO [错误] 桌面上没有可更新的Throne程序包！
    ECHO 请把Throne.zip复制到桌面上并重新操作...
    TIMEOUT /T 5 >NUL
    GOTO :EOF
)

:: 4. 检查并强制/提示关闭相关进程
SET "Process1=Throne.exe"
SET "Process2=ThroneCore.exe"
CALL :CheckAndKill "%Process1%"
CALL :CheckAndKill "%Process2%"

:: 5. 备份就的配置文件 (如果存在)
IF EXIST "C:\Software\Throne\config" (
    ECHO 正在备份原有配置文件...
    XCOPY "C:\Software\Throne\config" "C:\Software\Throne_Config_Backup\" /E /R /Y >NUL 2>NUL
)

:: 6. 删除旧程序目录
IF EXIST "C:\Software\Throne\" (
    ECHO 正在清理旧版本文件..
    RD /S /Q "C:\Software\Throne\" >NUL 2>NUL
)

:: 7. 解压新版本
ECHO 正在解压新版本...
"C:\Program Files\7-Zip\7z.exe" x -y "Throne*.zip" -O"C:\Software\" >NUL

:: 8. 恢复原有的配置文件
IF EXIST "C:\Software\Throne_Config_Backup" (
    ECHO 正在恢复你的配置文件...
    :: 先删除新解压出来的空白config目录（如果有）
    IF EXIST "C:\Software\Throne\config" RD /S /Q "C:\Software\Throne\config" >NUL
    :: 把备份的配置一如新程序目录
    XCOPY "C:\Software\Throne_Config_Backup" "C:\Software\Throne\config\" /E /R /Y >NUL 2>NUL
    :: 清理临时备份目录
    RD /S /Q "C:\Software\Throne_Config_Backup" >NUL 2>NUL
)

:: 9. 更新成功后为 Throne 添加 gpedit 可见的持久放行规则
IF NOT EXIST "C:\Software\Throne\Throne.exe" (
    ECHO [错误] 未找到 Throne.exe，无法配置防火墙。
    SET "UPDATE_FAILED=1"
) ELSE IF NOT EXIST "C:\Software\Throne\ThroneCore.exe" (
    ECHO [错误] 未找到 ThroneCore.exe，无法配置防火墙。
    SET "UPDATE_FAILED=1"
) ELSE (
    CALL :configure_firewall
    IF ERRORLEVEL 1 SET "UPDATE_FAILED=1"
)
IF "%UPDATE_FAILED%"=="1" GOTO :update_failed

:: 10. 清理桌面压缩包并退出
ECHO.
IF EXIST "%FW_RESULT%" DEL /F /Q "%FW_RESULT%" >NUL 2>NUL
IF EXIST "%FW_LOG%" DEL /F /Q "%FW_LOG%" >NUL 2>NUL
DEL /Q Throne*.zip
ECHO Throne 已更新完成......5秒后自动退出
ECHO.
TIMEOUT /T 5
exit /b

:: ================= 防火墙配置子程序 =================
:configure_firewall
IF NOT EXIST "%FW_HELPER%" (
    ECHO [错误] 防火墙辅助脚本缺失：%FW_HELPER%
    EXIT /B 1
)
IF EXIST "%FW_RESULT%" DEL /F /Q "%FW_RESULT%" >NUL 2>NUL
IF EXIST "%FW_LOG%" DEL /F /Q "%FW_LOG%" >NUL 2>NUL
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%FW_HELPER%" -Elevate -ResultPath "%FW_RESULT%" -RuleGroup "WinBox Throne Updater" -ProgramPathText "C:\Software\Throne\Throne.exe|C:\Software\Throne\ThroneCore.exe" > "%FW_LOG%" 2>&1
IF ERRORLEVEL 1 (
    ECHO [错误] 防火墙规则创建失败。
    ECHO 请查看日志：%FW_LOG%
    IF EXIST "%FW_RESULT%" ECHO 结果文件：%FW_RESULT%
    EXIT /B 1
)
IF NOT EXIST "%FW_RESULT%" (
    ECHO [错误] 防火墙脚本未生成结果文件。
    ECHO 请查看日志：%FW_LOG%
    EXIT /B 1
)
FINDSTR /X /C:"OK" "%FW_RESULT%" >NUL 2>NUL
IF ERRORLEVEL 1 (
    ECHO [错误] 防火墙脚本返回失败结果。
    ECHO 结果文件：%FW_RESULT%
    ECHO 请查看日志：%FW_LOG%
    EXIT /B 1
)
ECHO 已为 Throne 添加 gpedit 可见的出站放行规则。
EXIT /B 0

:: ================= 更新失败处理 =================
:update_failed
ECHO.
ECHO Throne 更新未完全成功。
ECHO 已更新的程序文件不会回滚；源压缩包已保留。
ECHO 源压缩包：%userprofile%\Desktop\Throne*.zip
IF EXIST "%FW_LOG%" ECHO 防火墙日志：%FW_LOG%
IF EXIST "%FW_RESULT%" ECHO 防火墙结果：%FW_RESULT%
ECHO.
TIMEOUT /T 10
EXIT /B 1

:: ================= 进程检查子程序 =================
:CheckAndKill
TASKLIST | FIND /I "%~1" >NUL
IF %ERRORLEVEL% EQU 0 (
    ECHO.
    ECHO [提示] 检查到 %~1 正在运行
    ECHO 请手动关闭所有正在运行的代理软件，然后按任意键继续更新...
    PAUSE >NUL
    :: 清平并重新检查该进程
    CLS
    GOTO :CheckAndKill
)
GOTO :EOF
