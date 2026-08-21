@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion
set "SOFTWARE_NAME=火狐浏览器"
set "DOWNLOAD_PAGE=https://www.mozilla.org/zh-CN/firefox/download/thanks/"
set "DL_URL=https://download.mozilla.org/?product=firefox-latest&os=win64&lang=zh-CN"
echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "latest", "url": "%DL_URL%", "filename": "Firefox-latest.exe", "architecture": "x64", "source": "%DOWNLOAD_PAGE%", "notes": "火狐浏览器官方直链，始终指向最新版。"}
exit /b 0
