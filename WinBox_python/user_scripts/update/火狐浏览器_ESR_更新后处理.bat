@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

rem Firefox ESR 更新后脚本。
rem 参数约定由 WinBox 更新引擎传入：
rem   %1 下载文件路径
rem   %2 安装目录，例如 C:\software\Mozilla Firefox
rem   %3 目标目录
rem   %4 软件名称
rem 本脚本负责创建桌面快捷方式，并检查更新后的主程序是否存在。

set "INSTALL_DIR=%~2"
set "SOFTWARE_NAME=%~4"
if not defined INSTALL_DIR set "INSTALL_DIR=C:\software\Mozilla Firefox"

set "FIREFOX_EXE=%INSTALL_DIR%\Mozilla Firefox\firefox.exe"
if not exist "%FIREFOX_EXE%" (
    echo 未找到 Firefox 主程序：%FIREFOX_EXE%
    exit /b 1
)

echo.
echo [%SOFTWARE_NAME%] 更新后处理
echo 主程序：%FIREFOX_EXE%

powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$desk=[Environment]::GetFolderPath('Desktop'); $lnk=Join-Path $desk 'Firefox ESR.lnk'; $target=$env:FIREFOX_EXE; $ws=New-Object -ComObject WScript.Shell; $s=$ws.CreateShortcut($lnk); $s.TargetPath=$target; $s.WorkingDirectory=(Split-Path $target); $s.IconLocation=$target + ',0'; $s.Save()" >nul 2>nul
if errorlevel 1 (
    echo 桌面快捷方式创建失败，可手动从安装目录启动 Firefox。
    exit /b 1
)

echo 已创建 Firefox ESR 桌面快捷方式。
echo Firefox ESR 后置处理完成。
exit /b 0
