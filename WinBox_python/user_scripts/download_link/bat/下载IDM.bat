@echo off
chcp 65001 >nul 2>&1
setlocal EnableExtensions DisableDelayedExpansion

:: 获取 IDM 官方安装包链接。联网必须使用 WinBox 注入的内置 curl；
:: PowerShell 仅解析 curl 已下载到临时目录的 HTML，不进行网络请求。
set "SOFTWARE_NAME=IDM"
set "DOWNLOAD_PAGE=https://www.internetdownloadmanager.com/download.html"
set "CURL_PATH=%WINBOX_CURL%"
set "HTML_FILE=%TEMP%\winbox_idm_%RANDOM%%RANDOM%.html"
set "RESULT_FILE=%TEMP%\winbox_idm_%RANDOM%%RANDOM%.txt"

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

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0get_idm_url.ps1" "%HTML_FILE%" > "%RESULT_FILE%" 2>nul
if errorlevel 1 goto :parse_failed
for %%F in ("%RESULT_FILE%") do if %%~zF EQU 0 goto :parse_failed
type "%RESULT_FILE%"
del "%HTML_FILE%" "%RESULT_FILE%" >nul 2>&1
exit /b 0

:fetch_failed
del "%HTML_FILE%" "%RESULT_FILE%" >nul 2>&1
echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法使用 WinBox 内置 curl 获取 IDM 下载页面"}
exit /b 1

:parse_failed
del "%HTML_FILE%" "%RESULT_FILE%" >nul 2>&1
echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法从 IDM 下载页面提取安装包链接"}
exit /b 1
