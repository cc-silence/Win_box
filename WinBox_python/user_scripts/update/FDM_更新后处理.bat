@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

rem Free Download Manager 更新后收尾脚本。
rem 参数约定由 WinBox 更新引擎传入：
rem   %1 下载文件路径
rem   %2 安装目录
rem   %3 目标目录
rem   %4 软件名称
rem 本脚本只做低风险收尾：检查安装目录、可选复制默认配置、创建桌面快捷方式。

set "DOWNLOAD_FILE=%~1"
set "INSTALL_DIR=%~2"
set "SOFTWARE_NAME=%~4"

if not defined INSTALL_DIR set "INSTALL_DIR=C:\Software\FDM"

echo.
echo [%SOFTWARE_NAME%] 更新后处理
echo 下载文件：%DOWNLOAD_FILE%
echo 安装目录：%INSTALL_DIR%
echo.

if not exist "%INSTALL_DIR%" (
    echo 未找到安装目录：%INSTALL_DIR%
    echo 请确认安装参数里的 {INSTALL_DIR} 是否正确。
    exit /b 1
)

set "FDM_EXE="
if exist "%INSTALL_DIR%\Free Download Manager.exe" set "FDM_EXE=%INSTALL_DIR%\Free Download Manager.exe"
if not defined FDM_EXE if exist "%INSTALL_DIR%\fdm.exe" set "FDM_EXE=%INSTALL_DIR%\fdm.exe"

if not defined FDM_EXE (
    echo 未找到 FDM 主程序。
    echo 请在安装目录里确认主程序名称，然后调整此后置脚本。
    exit /b 1
)

rem 如果脚本旁边放了 fdm_db.sqlite，并且用户本机还没有 FDM 配置，就复制一份默认配置。
rem 这个文件不是必须资源，缺失时不会导致更新失败。
set "FDM_CONFIG_DIR=%LOCALAPPDATA%\Softdeluxe\Free Download Manager"
set "DEFAULT_DB=%~dp0fdm_db.sqlite"
if exist "%DEFAULT_DB%" (
    if not exist "%FDM_CONFIG_DIR%" md "%FDM_CONFIG_DIR%" >nul 2>nul
    if not exist "%FDM_CONFIG_DIR%\db.sqlite" (
        copy /y "%DEFAULT_DB%" "%FDM_CONFIG_DIR%\db.sqlite" >nul 2>nul
        if errorlevel 1 (
            echo 默认配置复制失败：%FDM_CONFIG_DIR%\db.sqlite
        ) else (
            echo 已复制 FDM 默认配置。
        )
    ) else (
        echo 已存在用户 FDM 配置，跳过默认配置复制。
    )
)

rem 创建桌面快捷方式，方便确认安装结果。
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$desk=[Environment]::GetFolderPath('Desktop'); $lnk=Join-Path $desk 'Free Download Manager.lnk'; $ws=New-Object -ComObject WScript.Shell; $s=$ws.CreateShortcut($lnk); $s.TargetPath=$env:FDM_EXE; $s.WorkingDirectory=(Split-Path $env:FDM_EXE); $s.IconLocation=$env:FDM_EXE + ',0'; $s.Save()" >nul 2>nul
if errorlevel 1 (
    echo 桌面快捷方式创建失败，可手动从安装目录启动 FDM。
) else (
    echo 已创建桌面快捷方式。
)

echo.
echo FDM 后置处理完成。
exit /b 0
