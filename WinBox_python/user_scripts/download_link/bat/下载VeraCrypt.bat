@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: 获取 VeraCrypt 最新版本和 Windows 安装包下载链接
:: 从官网下载页提取版本号，拼接 launchpad.net 直链

set "SOFTWARE_NAME=VeraCrypt"
set "DOWNLOAD_PAGE=https://www.veracrypt.fr/en/Downloads.html"

:: 下载页面 HTML，-L 跟随 301 跳转
"%WINBOX_CURL%" -s -k -L -o "%TEMP%\vc_page.html" "%DOWNLOAD_PAGE%" 2>nul
if not exist "%TEMP%\vc_page.html" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法下载 VeraCrypt 下载页面"}
    exit /b 1
)

:: 用 PowerShell 从标题提取版本号
:: 标题格式：Latest Stable Release - 1.26.29 (Tuesday June 9th, 2026)
for /f "delims=" %%a in ('powershell -NoProfile -Command "$h=Get-Content -Raw '%TEMP%\vc_page.html';$m=[regex]::Match($h,'Latest\s+Stable\s+Release\s*-\s*(\d+(?:\.\d+)+)');if($m.Success){Write-Output $m.Groups[1].Value}else{Write-Output ''}"') do set "VER=%%a"

if not defined VER (
    del /f /q "%TEMP%\vc_page.html" >nul 2>&1
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法从下载页面提取版本号"}
    exit /b 1
)

:: 构造下载链接和文件名
set "DL_URL=https://launchpad.net/veracrypt/trunk/!VER!/+download/VeraCrypt%%20Setup%%20!VER!.exe"
set "FILENAME=VeraCrypt_Setup_!VER!.exe"

del /f /q "%TEMP%\vc_page.html" >nul 2>&1

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "universal", "source": "%DOWNLOAD_PAGE%", "notes": "VeraCrypt 官网 launchpad.net 直链（自动适配 x64/x86）。"}
exit /b 0
