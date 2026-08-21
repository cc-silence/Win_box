@echo off
chcp 65001 >nul 2>&1
setlocal EnableExtensions DisableDelayedExpansion

:: 获取 VirtualBox 最新版本、主安装包和扩展包下载链接。
:: 联网必须使用 WinBox 注入的内置 curl；PowerShell 仅解析本地临时 HTML。
set "SOFTWARE_NAME=VirtualBox"
set "DOWNLOAD_PAGE=https://www.virtualbox.org/wiki/Downloads"
set "CURL_PATH=%WINBOX_CURL%"
set "HTML_FILE=%TEMP%\winbox_virtualbox_%RANDOM%%RANDOM%.html"
set "RESULT_FILE=%TEMP%\winbox_virtualbox_%RANDOM%%RANDOM%.txt"

if not defined CURL_PATH (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "未检测到 WinBox 内置 curl 环境"}
    exit /b 1
)
if not exist "%CURL_PATH%" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "WinBox 内置 curl 不存在"}
    exit /b 1
)

"%CURL_PATH%" -k -sL --max-time 25 -o "%HTML_FILE%" "%DOWNLOAD_PAGE%" 2>nul
if errorlevel 1 goto :fetch_failed
if not exist "%HTML_FILE%" goto :fetch_failed

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0get_vbox_urls.ps1" "%HTML_FILE%" > "%RESULT_FILE%" 2>nul
if errorlevel 1 goto :parse_failed
for %%F in ("%RESULT_FILE%") do if %%~zF EQU 0 goto :parse_failed
type "%RESULT_FILE%"
del "%HTML_FILE%" "%RESULT_FILE%" >nul 2>&1
exit /b 0

:fetch_failed
del "%HTML_FILE%" "%RESULT_FILE%" >nul 2>&1
echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法使用 WinBox 内置 curl 获取 VirtualBox 下载页面"}
exit /b 1

:parse_failed
del "%HTML_FILE%" "%RESULT_FILE%" >nul 2>&1
echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法从 VirtualBox 下载页面提取 Windows 安装包链接"}
exit /b 1
