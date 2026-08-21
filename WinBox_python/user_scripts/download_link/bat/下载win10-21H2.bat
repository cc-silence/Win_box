@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: 获取 Win10 21H2 最新月度累积更新 .msu 下载链接。
:: 公共 BAT 使用 WinBox 内置 curl 联网，PowerShell 只解析本地 HTML。

:: 读取架构参数
set "ARCH=%~1"
if not defined ARCH set "ARCH=x64"
if /i not "%ARCH%"=="x64" if /i not "%ARCH%"=="x86" set "ARCH=x64"

call "%~dp0下载Windows更新.bat" "Windows 10 21H2" "%ARCH%"
exit /b %errorlevel%
