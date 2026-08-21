@echo off
chcp 936 >nul 2>&1

::版本:01
@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
title GOST 内核更新 & color 0a
MODE con: COLS=60 lines=28 >nul 2>nul

:: %1 = WinBox 引擎传入的压缩包完整路径
set "PACKAGE=%~1"
if not defined PACKAGE (
    echo {"success":false,"error":"未指定压缩包路径"}
    exit /b 1
)
if not exist "%PACKAGE%" (
    echo {"success":false,"error":"压缩包不存在：%PACKAGE%"}
    exit /b 1
)

echo.
echo ====== 开始更新 GOST 内核 ======

:: ============ 更新单独安装的 GOST ============
IF EXIST "C:\software\gost" (
    powershell -NoProfile -Command "Expand-Archive -Path '%PACKAGE%' -DestinationPath 'C:\software\gost' -Force"
    echo 独立 GOST 内核已更新。
) ELSE (
    echo 没有安装独立 GOST，跳过。
)

:: ============ 更新 SimProxy 中的 GOST ============
IF EXIST "C:\software\simproxy" (
    if not exist "C:\software\simproxy\proxy\gost" md "C:\software\simproxy\proxy\gost" >nul 2>nul
    powershell -NoProfile -Command "Expand-Archive -Path '%PACKAGE%' -DestinationPath 'C:\software\simproxy\proxy\gost' -Force"
    echo SimProxy 中的 GOST 内核已更新。
) ELSE (
    echo 没有安装 SimProxy，跳过。
)

echo.
echo GOST 内核更新完成。
timeout /t 5 >nul
exit /b 0
