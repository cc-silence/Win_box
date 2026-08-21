@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: 获取 Nekoray 最新版本和 Windows 64 位压缩包下载链接
:: 输出 JSON 格式与 Python 脚本一致，供 WinBox 解析

set "SOFTWARE_NAME=Nekoray"
set "GITHUB_OWNER=MatsuriDayo"
set "GITHUB_REPO=nekoray"
set "RELEASE_PAGE=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases"

:: 通过 releases/latest 跳转获取 tag，避免 GitHub API 频率限制。
for /f "tokens=*" %%i in ('"%WINBOX_CURL%" -k -sL -o nul -w "%%{url_effective}" "%RELEASE_PAGE%/latest" 2^>nul') do set "LATEST_URL=%%i"

for /f "usebackq delims=" %%a in (`powershell -NoProfile -Command "$u=$args[0]; if($u -match '/releases/tag/([^/?#]+)'){ $matches[1] }" "!LATEST_URL!"`) do set "TAG=%%a"

if not defined TAG (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "无法获取版本号"}
    exit /b 1
)

:: 构造下载链接（windows64.zip）
set "DL_URL=https://github.com/%GITHUB_OWNER%/%GITHUB_REPO%/releases/download/!TAG!/nekoray-!TAG!-windows64.zip"
set "FILENAME=nekoray-!TAG!-windows64.zip"

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!TAG!", "url": "!DL_URL!", "filename": "!FILENAME!", "architecture": "x64", "source": "%RELEASE_PAGE%", "notes": "Nekoray !TAG! 仅提供 64 位版本，下载后解压得到 exe。"}
exit /b 0
