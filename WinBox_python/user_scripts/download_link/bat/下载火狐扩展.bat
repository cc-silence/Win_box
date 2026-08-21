@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: 获取火狐扩展最新版本和 .xpi 下载链接
:: 支持的扩展：Privacy Badger、uBlock Origin、NoScript、Single File、User-Agent Switcher、FDM、IDM

set "ADDON_HOST=https://addons.mozilla.org/zh-TW/firefox/addon/"

:: 扩展列表
set "EXT_COUNT=7"
set "EXT_1=privacy-badger17"
set "EXT_2=ublock-origin"
set "EXT_3=noscript"
set "EXT_4=single-file"
set "EXT_5=user-agent-string-switcher"
set "EXT_6=free-download-manager-addon"
set "EXT_7=tonec-idm-integration-module"

set "NAME_1=Privacy Badger"
set "NAME_2=uBlock Origin"
set "NAME_3=NoScript"
set "NAME_4=Single File"
set "NAME_5=User-Agent Switcher"
set "NAME_6=FDM 扩展"
set "NAME_7=IDM 扩展"

:: 检查是否指定了扩展
if "%~1"=="" (
    echo {"success": false, "name": "火狐扩展", "error": "请指定扩展编号 (1-7)"}
    exit /b 1
)

set "CHOICE=%~1"
if %CHOICE% lss 1 (
    echo {"success": false, "name": "火狐扩展", "error": "无效的扩展编号"}
    exit /b 1
)
if %CHOICE% gtr %EXT_COUNT% (
    echo {"success": false, "name": "火狐扩展", "error": "无效的扩展编号"}
    exit /b 1
)

set "SLUG=!EXT_%CHOICE%!"
set "EXT_NAME=!NAME_%CHOICE%!"
set "PAGE_URL=%ADDON_HOST%!SLUG!/"

:: 下载扩展页面
"%WINBOX_CURL%" -s -k -o "%TEMP%\ffext_page.html" "!PAGE_URL!" 2>nul
if not exist "%TEMP%\ffext_page.html" (
    echo {"success": false, "name": "火狐扩展 - !EXT_NAME!", "error": "无法下载扩展页面"}
    exit /b 1
)

:: 提取 .xpi 下载链接
set "XPI_URL="
for /f "tokens=*" %%a in ('findstr /i /r "addons.mozilla.org/firefox/downloads.*xpi" "%TEMP%\ffext_page.html" 2^>nul') do (
    set "LINE=%%a"
    :: 清理 HTML 标签
    set "LINE=!LINE:*href=!"
    set "LINE=!LINE:"=!"
    set "LINE=!LINE: =!"
    if "!LINE:~0,4!"=="http" (
        set "XPI_URL=!LINE!"
    )
)

if not defined XPI_URL (
    echo {"success": false, "name": "火狐扩展 - !EXT_NAME!", "error": "无法从扩展页面提取 .xpi 下载链接"}
    exit /b 1
)

:: 提取文件名
for %%f in ("!XPI_URL!") do set "FILENAME=%%~nxf"

del /f /q "%TEMP%\ffext_page.html" >nul 2>&1

echo {"success": true, "name": "火狐扩展 - !EXT_NAME!", "version": "latest", "url": "!XPI_URL!", "filename": "!FILENAME!", "architecture": "all", "source": "!PAGE_URL!", "notes": "火狐扩展 !EXT_NAME!，从 Mozilla Add-ons 页面提取。"}
exit /b 0
