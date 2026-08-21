@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion

rem 获取 FDM (Free Download Manager) 最新版本和 Windows 安装包下载链接
rem 调用同目录 get_fdm_url.ps1 提取 URL 和版本号

set "SOFTWARE_NAME=FDM"
set "DOWNLOAD_PAGE=https://www.freedownloadmanager.org/download.htm"

rem 检测系统架构
set "ARCH=x64"
if "%PROCESSOR_ARCHITECTURE%"=="x86" if not defined PROCESSOR_ARCHITEW6432 set "ARCH=x86"

rem 下载页面 HTML
"%WINBOX_CURL%" -s -k -o "%TEMP%\fdm_page.html" "%DOWNLOAD_PAGE%" 2>nul
if not exist "%TEMP%\fdm_page.html" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法下载 FDM 下载页面"}
    exit /b 1
)

rem 调用 PS1 脚本提取 URL 和版本号
set "PS_OUT=%TEMP%\fdm_result.txt"
del /f /q "%PS_OUT%" >nul 2>&1
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0get_fdm_url.ps1" >"%PS_OUT%" 2>nul

set "RAW_OUTPUT="
if exist "%PS_OUT%" (
    set /p RAW_OUTPUT=<"%PS_OUT%"
)

if not defined RAW_OUTPUT (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法从 FDM 下载页面提取下载链接"}
    del /f /q "%TEMP%\fdm_page.html" >nul 2>&1
    del /f /q "%PS_OUT%" >nul 2>&1
    exit /b 1
)

rem 解析 PS1 输出：URL|版本号
for /f "tokens=1,2 delims=|" %%a in ("!RAW_OUTPUT!") do (
    set "DL_URL=%%a"
    set "VER=%%b"
)

rem 提取文件名
for %%f in ("!DL_URL!") do set "FILENAME=%%~nxf"

del /f /q "%TEMP%\fdm_page.html" >nul 2>&1
del /f /q "%PS_OUT%" >nul 2>&1

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "%ARCH%", "source": "%DOWNLOAD_PAGE%", "notes": "FDM 官网直链。"}
exit /b 0
