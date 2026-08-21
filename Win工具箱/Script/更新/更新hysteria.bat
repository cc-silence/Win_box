@echo off
chcp 936 >nul
setlocal EnableExtensions

set "POWERSHELL=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
set "FW_HELPER=%~dp0WinBoxGPO防火墙.ps1"
if /i "%~1"=="--self-test" goto :self_test

set "date0=%date:~5,2%%date:~8,2%"
xcopy "%userprofile%\Downloads\软件下载%date0%\hysteria-windows*.exe" "%userprofile%\Desktop\" /r /y >nul 2>nul
cd /d "%userprofile%\Desktop"
title %~n0
color 0a
mode con: cols=60 lines=28 >nul 2>nul
echo.

if not exist "hysteria-windows-*.exe" (
    echo 桌面没有可更新的 hysteria 内核文件，请先下载 hysteria。
    timeout /t 10 /nobreak >nul 2>nul
    exit /b 1
)

set "SRC="
if exist "hysteria-windows-amd64.exe" set "SRC=hysteria-windows-amd64.exe"
if not defined SRC if exist "hysteria-windows-386.exe" set "SRC=hysteria-windows-386.exe"
if not defined SRC (
    echo 未找到有效的 hysteria 内核文件。
    timeout /t 5 /nobreak >nul 2>nul
    exit /b 1
)

set "FW_RESULT=%TEMP%\winbox-hysteria-fw.txt"
set "FW_LOG=%TEMP%\winbox-hysteria-fw.log"
set "UPDATED_ANY=0"
set "UPDATED_V2RAYN=0"
set "UPDATE_FAILED=0"
taskkill /f /im hysteria.exe >nul 2>nul

:: simproxy 内核更新：目录不存在表示未安装，不读取前一条命令的 errorlevel。
if exist "C:\software\simproxy\proxy\hysteria2\" (
    copy /y "%SRC%" "C:\software\simproxy\proxy\hysteria2\hysteria.exe" >nul
    if errorlevel 1 (
        echo 复制到 simproxy 失败，请检查目录权限或文件占用。
        set "UPDATE_FAILED=1"
    ) else if exist "C:\software\simproxy\proxy\hysteria2\hysteria.exe" (
        echo simproxy 中的 hysteria 内核已更新。
        set "UPDATED_ANY=1"
    ) else (
        echo simproxy 目标文件未生成，更新失败。
        set "UPDATE_FAILED=1"
    )
) else (
    echo 未安装 simproxy 的 hysteria 内核，已跳过。
)

:: v2rayN 内核更新。
if exist "C:\software\v2rayN\" (
    if not exist "C:\software\v2rayN\bin\hysteria2\" md "C:\software\v2rayN\bin\hysteria2\" >nul 2>nul
    if exist "C:\software\v2rayN\bin\hysteria2\" (
        taskkill /f /im v2rayN.exe >nul 2>nul
        copy /y "%SRC%" "C:\software\v2rayN\bin\hysteria2\hysteria.exe" >nul
        if errorlevel 1 (
            echo 复制到 v2rayN 失败，请检查目录权限或文件占用。
            set "UPDATE_FAILED=1"
        ) else if exist "C:\software\v2rayN\bin\hysteria2\hysteria.exe" (
            echo v2rayN 中的 hysteria 内核已更新。
            set "UPDATED_ANY=1"
            set "UPDATED_V2RAYN=1"
        ) else (
            echo v2rayN 目标文件未生成，更新失败。
            set "UPDATE_FAILED=1"
        )
    ) else (
        echo 无法创建 v2rayN 的 hysteria2 目录。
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

if exist "%FW_RESULT%" del /f /q "%FW_RESULT%" >nul 2>nul
if exist "%FW_LOG%" del /f /q "%FW_LOG%" >nul 2>nul
del /q "hysteria-windows-*.exe" >nul 2>nul
echo.
echo hysteria 内核更新完成。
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
"%POWERSHELL%" -NoProfile -ExecutionPolicy Bypass -File "%FW_HELPER%" -Elevate -ResultPath "%FW_RESULT%" -RuleGroup "C:\software\v2rayN\bin\hysteria2\hysteria.exe" -ProgramPath "C:\software\v2rayN\bin\hysteria2\hysteria.exe" > "%FW_LOG%" 2>&1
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
echo 已为 v2rayN 的 hysteria 内核创建 gpedit 可见的防火墙规则。
exit /b 0

:update_failed
echo.
echo hysteria 内核更新未完整完成。
echo 已成功复制的程序不会回滚，失败现场和源文件已保留。
if exist "%FW_LOG%" echo 防火墙启动日志：%FW_LOG%
if exist "%FW_RESULT%" echo 防火墙结果文件：%FW_RESULT%
echo 源文件：%userprofile%\Desktop\%SRC%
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
