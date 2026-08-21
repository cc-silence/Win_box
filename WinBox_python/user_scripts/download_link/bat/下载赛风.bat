@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: 获取赛风 (Psiphon3) 最新下载链接。
:: 使用 psiphon3.exe 直链重定向跟随方式，不解析 HTML，避免页面结构变化导致失效。
:: 与 Python 版下载脚本（下载_赛风.py）使用同一 URL 源。

set "SOFTWARE_NAME=赛风"
set "PSIPHON_URL=https://psiphon.ca/psiphon3.exe"

:: 跟随重定向获取最终下载 URL（优先 HEAD，HEAD 方式不下载文件体）
"%WINBOX_CURL%" -k -sIL -o nul -w "%%{url_effective}" "%PSIPHON_URL%" > "%TEMP%\psiphon_url.txt" 2>nul
set /p "FINAL_URL=" < "%TEMP%\psiphon_url.txt"

:: 如果 HEAD 方式失败（某些服务器对 HEAD 不支持），改用 GET 方式
if not defined FINAL_URL (
    "%WINBOX_CURL%" -k -sL -o nul -w "%%{url_effective}" "%PSIPHON_URL%" > "%TEMP%\psiphon_url.txt" 2>nul
    set /p "FINAL_URL=" < "%TEMP%\psiphon_url.txt"
)

del /f /q "%TEMP%\psiphon_url.txt" >nul 2>&1

if not defined FINAL_URL (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法获取重定向后的下载链接"}
    exit /b 1
)

:: 从最终 URL 提取文件名
for %%f in ("!FINAL_URL!") do set "FILENAME=%%~nxf"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "latest", "url": "!FINAL_URL!", "filename": "!FILENAME!", "architecture": "x86", "source": "%PSIPHON_URL%", "notes": "赛风官网直链重定向获取。"}
exit /b 0
