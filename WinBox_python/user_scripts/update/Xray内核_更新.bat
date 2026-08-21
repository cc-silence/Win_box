@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion

:: Xray 内核更新脚本（移植自旧版更新xray内核.bat）
:: 调用方式：Xray内核_更新.bat <压缩包路径>
:: %1 = WinBox 更新引擎传入的已下载压缩包路径

set "PACKAGE=%~1"
if not defined PACKAGE (
    echo {"success":false,"error":"未指定压缩包路径"}
    exit /b 1
)
if not exist "%PACKAGE%" (
    echo {"success":false,"error":"压缩包不存在：%PACKAGE%"}
    exit /b 1
)

title Xray 内核更新 & color 0a
MODE con: COLS=60 lines=28
echo.

:: ============ 更新 Qv2ray 中的 xray ============
IF EXIST "C:\software\Qv2ray" (
    if not exist "C:\software\Qv2ray\config\vcore\xray" md "C:\software\Qv2ray\config\vcore\xray"
    :: 保存配置（旧脚本逻辑：移走 config.json，解压后再恢复）
    if exist "C:\software\Qv2ray\config\vcore\xray\config.json" (
        move /y "C:\software\Qv2ray\config\vcore\xray\config.json" "%TEMP%\qv2ray_config.json" >nul 2>nul
    )
    powershell -NoProfile -Command "Expand-Archive -Path '%PACKAGE%' -DestinationPath 'C:\software\Qv2ray\config\vcore\xray' -Force"
    if exist "%TEMP%\qv2ray_config.json" (
        move /y "%TEMP%\qv2ray_config.json" "C:\software\Qv2ray\config\vcore\xray\config.json" >nul 2>nul
    )
    echo Qv2ray 中的 Xray 内核已更新……
) ELSE (
    echo 没有安装 Qv2ray，跳过
)

:: ============ 更新 v2rayN 中的 xray ============
IF EXIST "C:\software\v2rayN" (
    if not exist "C:\software\v2rayN\bin\Xray" md "C:\software\v2rayN\bin\Xray"
    powershell -NoProfile -Command "Expand-Archive -Path '%PACKAGE%' -DestinationPath 'C:\software\v2rayN\bin\Xray' -Force"
    echo v2rayN 中的 Xray 内核已更新……
) ELSE (
    echo 没有安装 v2rayN，跳过
)

:: ============ 更新 SimProxy 中的 xray ============
IF EXIST "C:\software\simproxy" (
    if not exist "C:\software\simproxy\proxy\xray" md "C:\software\simproxy\proxy\xray"
    powershell -NoProfile -Command "Expand-Archive -Path '%PACKAGE%' -DestinationPath 'C:\software\simproxy\proxy\xray' -Force"
    echo SimProxy 中的 Xray 内核已更新……
) ELSE (
    echo 没有安装 SimProxy，跳过
)

:: 旧脚本最后删除桌面压缩包，WinBox 通过 cleanup_archive 控制，此处不做
echo.
echo Xray 内核已更新完成
timeout /t 3 >nul
exit /b 0
