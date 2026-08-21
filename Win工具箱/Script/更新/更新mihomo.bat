@ECHO OFF
chcp 936 >nul
setlocal EnableExtensions
set "POWERSHELL=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
set "FW_HELPER=%~dp0WinBoxGPO防火墙.ps1"
if /i "%~1"=="--self-test" goto :self_test

set "date0=%date:~5,2%%date:~8,2%"
xcopy "%userprofile%\Downloads\软件下载%date0%\mihomo-windows*.zip" "%userprofile%\Desktop\" /r /y >nul 2>nul
cd /d "%userprofile%\Desktop"
title %~n0
color 0a
mode con: cols=60 lines=28 >nul 2>nul
echo.

if not exist "mihomo-windows-*.zip" (
    echo 桌面没有可更新的 mihomo 内核安装包，请先下载 mihomo。
    timeout /t 10 /nobreak >nul 2>nul
    exit /b 1
)

set "SEVENZIP=C:\Program Files\7-Zip\7z.exe"
if not exist "%SEVENZIP%" (
    echo 缺少 7-Zip，无法解压 mihomo 压缩包。
    timeout /t 5 /nobreak >nul 2>nul
    exit /b 1
)

:: 解压到临时目录，取出 mihomo 可执行文件并统一命名为 mihomo.exe
set "WORK=%TEMP%\winbox-mihomo-update"
if exist "%WORK%" rd /s /q "%WORK%" >nul 2>nul
md "%WORK%\extract" >nul 2>nul
if not exist "%WORK%\extract" (
    echo 无法创建临时目录：%WORK%\extract
    timeout /t 5 /nobreak >nul 2>nul
    exit /b 1
)

:: 解压 mihomo 压缩包
"%SEVENZIP%" x -y "mihomo-windows-*.zip" -o"%WORK%\extract" >nul 2>nul
if errorlevel 1 (
    echo 解压 mihomo 压缩包失败。
    timeout /t 5 /nobreak >nul 2>nul
    exit /b 1
)

:: 找到 exe 并统一命名为 mihomo.exe（支持三种命名）
set "STAGED_EXE="
if exist "%WORK%\extract\mihomo-windows-amd64.exe" set "STAGED_EXE=%WORK%\extract\mihomo-windows-amd64.exe"
if not defined STAGED_EXE if exist "%WORK%\extract\mihomo-windows-386.exe" set "STAGED_EXE=%WORK%\extract\mihomo-windows-386.exe"
if not defined STAGED_EXE if exist "%WORK%\extract\mihomo.exe" set "STAGED_EXE=%WORK%\extract\mihomo.exe"
if not defined STAGED_EXE (
    echo 解压内未找到 mihomo 可执行文件。
    timeout /t 5 /nobreak >nul 2>nul
    exit /b 1
)

set "FW_RESULT=%TEMP%\winbox-mihomo-fw.txt"
set "FW_LOG=%TEMP%\winbox-mihomo-fw.log"
set "UPDATED_ANY=0"
set "UPDATED_V2RAYN=0"
set "UPDATE_FAILED=0"
taskkill /f /im mihomo.exe >nul 2>nul

:: simproxy 内核更新：目录不存在表示未安装，不读取前一条命令的 errorlevel。
if exist "C:\software\simproxy\proxy\mihomo\" (
    copy /y "%STAGED_EXE%" "C:\software\simproxy\proxy\mihomo\mihomo.exe" >nul
    if errorlevel 1 (
        echo 复制到 simproxy 失败，请检查目录权限或文件占用。
        set "UPDATE_FAILED=1"
    ) else if exist "C:\software\simproxy\proxy\mihomo\mihomo.exe" (
        echo simproxy 中的 mihomo 内核已更新。
        set "UPDATED_ANY=1"
    ) else (
        echo simproxy 目标文件未生成，更新失败。
        set "UPDATE_FAILED=1"
    )
) else (
    echo 未安装 simproxy 的 mihomo 组件，已跳过。
)

:: v2rayN 内核更新。
if exist "C:\software\v2rayN\" (
    if not exist "C:\software\v2rayN\bin\mihomo\" md "C:\software\v2rayN\bin\mihomo\" >nul 2>nul
    if exist "C:\software\v2rayN\bin\mihomo\" (
        taskkill /f /im v2rayN.exe >nul 2>nul
        copy /y "%STAGED_EXE%" "C:\software\v2rayN\bin\mihomo\mihomo.exe" >nul
        if errorlevel 1 (
            echo 复制到 v2rayN 失败，请检查目录权限或文件占用。
            set "UPDATE_FAILED=1"
        ) else if exist "C:\software\v2rayN\bin\mihomo\mihomo.exe" (
            echo v2rayN 中的 mihomo 内核已更新。
            set "UPDATED_ANY=1"
            set "UPDATED_V2RAYN=1"
        ) else (
            echo v2rayN 目标文件未生成，更新失败。
            set "UPDATE_FAILED=1"
        )
    ) else (
        echo 无法创建 v2rayN 的 mihomo 目录。
        set "UPDATE_FAILED=1"
    )
) else (
    echo 未安装 v2rayN，已跳过。
)

:: 只为成功更新后的 v2rayN 内核创建 gpedit 可见的 LocalGPO 规则。
if "%UPDATED_V2RAYN%"=="1" (
    call :configure_firewall
    if errorlevel 1 set "UPDATE_FAILED=1"
)

if "%UPDATED_ANY%"=="0" set "UPDATE_FAILED=1"
if "%UPDATE_FAILED%"=="1" goto :update_failed

:: 成功：清理临时目录与结果文件，删除桌面压缩包。
rd /s /q "%WORK%" >nul 2>nul
if exist "%FW_RESULT%" del /f /q "%FW_RESULT%" >nul 2>nul
if exist "%FW_LOG%" del /f /q "%FW_LOG%" >nul 2>nul
del /q "mihomo-windows-*.zip" >nul 2>nul
echo.
echo mihomo 内核更新完成。
echo.
timeout /t 5 /nobreak >nul 2>nul
exit /b 0

:configure_firewall
if not exist "%FW_HELPER%" (
    echo 防火墙辅助脚本缺失：%FW_HELPER%
    exit /b 1
)
if exist "%FW_RESULT%" del /f /q "%FW_RESULT%" >nul 2>nul
if exist "%FW_LOG%" del /f /q "%FW_LOG%" >nul 2>nul
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%FW_HELPER%" -Elevate -ResultPath "%FW_RESULT%" -RuleGroup "C:\software\v2rayN\bin\mihomo\mihomo.exe" -ProgramPath "C:\software\v2rayN\bin\mihomo\mihomo.exe" > "%FW_LOG%" 2>&1
if errorlevel 1 (
    echo 防火墙规则创建失败。
    echo 启动日志：%FW_LOG%
    if exist "%FW_RESULT%" echo 结果文件：%FW_RESULT%
    exit /b 1
)
if not exist "%FW_RESULT%" (
    echo 防火墙规则执行结果文件未生成。
    echo 启动日志：%FW_LOG%
    exit /b 1
)
findstr /x /c:"OK" "%FW_RESULT%" >nul 2>nul
if errorlevel 1 (
    echo 防火墙规则返回失败结果。
    echo 结果文件：%FW_RESULT%
    echo 启动日志：%FW_LOG%
    exit /b 1
)
echo 已为 v2rayN 的 mihomo 内核创建 gpedit 可见的防火墙规则。
exit /b 0

:update_failed
echo.
echo mihomo 内核更新未完整完成。
echo 已成功复制的程序不会回滚，失败现场与源压缩包已保留。
echo 源压缩包：%userprofile%\Desktop\mihomo-windows-*.zip
if exist "%FW_LOG%" echo 防火墙启动日志：%FW_LOG%
if exist "%FW_RESULT%" echo 防火墙结果文件：%FW_RESULT%
echo.
timeout /t 10 /nobreak >nul 2>nul
exit /b 1

:self_test
if not exist "%POWERSHELL%" exit /b 1
if not exist "%FW_HELPER%" exit /b 1
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%FW_HELPER%" -SelfTest >nul 2>nul
if errorlevel 1 exit /b 1
echo SELF_TEST_OK
exit /b 0