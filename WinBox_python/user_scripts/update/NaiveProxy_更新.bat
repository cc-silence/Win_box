@echo off
chcp 936 >nul 2>&1

::版本:01
@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
title NaiveProxy 内核更新 & color 0a
MODE con: COLS=60 lines=28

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
echo ====== 开始更新 NaiveProxy ======

:: ============ 更新单独安装的 naive ============
if not exist "C:\software\naive" md "C:\software\naive"
:: 备份 config.json
if exist "C:\software\naive\config.json" (
    copy /y "C:\software\naive\config.json" "%TEMP%\naive_config.json" >nul 2>nul
)
:: 解压到临时目录后移动所有文件（拍平目录结构）
powershell -NoProfile -Command "$t=Join-Path $env:TEMP ([System.IO.Path]::GetRandomFileName()); try{Expand-Archive -Path '%PACKAGE%' -DestinationPath $t -Force; if(Test-Path $t){Get-ChildItem $t -Recurse -File|Move-Item -Destination 'C:\software\naive' -Force}}catch{}; if(Test-Path $t){Remove-Item $t -Recurse -Force}"
:: 恢复 config.json
if exist "%TEMP%\naive_config.json" (
    copy /y "%TEMP%\naive_config.json" "C:\software\naive\config.json" >nul 2>nul
    del "%TEMP%\naive_config.json" >nul 2>nul
)
echo 独立 Naive 已更新。

:: ============ 更新 v2rayN 中的 naive ============
IF EXIST "C:\software\v2rayN" (
    if not exist "C:\software\v2rayN\bin\naiveproxy" md "C:\software\v2rayN\bin\naiveproxy"
    powershell -NoProfile -Command "$t=Join-Path $env:TEMP ([System.IO.Path]::GetRandomFileName()); try{Expand-Archive -Path '%PACKAGE%' -DestinationPath $t -Force; if(Test-Path $t){Get-ChildItem $t -Recurse -File|Move-Item -Destination 'C:\software\v2rayN\bin\naiveproxy' -Force}}catch{}; if(Test-Path $t){Remove-Item $t -Recurse -Force}"
    echo v2rayN 中的 Naive 内核已更新。
) ELSE (
    echo 没有安装 v2rayN，跳过。
)

:: ============ 更新 SimProxy 中的 naive ============
IF EXIST "C:\software\simproxy\simproxy.exe" (
    rd /s /q "C:\software\simproxy\proxy\naive\" >nul 2>nul
    md "C:\software\simproxy\proxy\naive\" >nul 2>nul
    powershell -NoProfile -Command "$t=Join-Path $env:TEMP ([System.IO.Path]::GetRandomFileName()); try{Expand-Archive -Path '%PACKAGE%' -DestinationPath $t -Force; if(Test-Path $t){Get-ChildItem $t -Recurse -File|Move-Item -Destination 'C:\software\simproxy\proxy\naive' -Force}}catch{}; if(Test-Path $t){Remove-Item $t -Recurse -Force}"
    echo SimProxy 中的 Naive 内核已更新。
) ELSE (
    echo 没有安装 SimProxy，跳过。
)

echo.
echo NaiveProxy 更新完成。
timeout /t 5 >nul
exit /b 0
