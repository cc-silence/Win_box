@echo off
chcp 65001 >nul 2>&1
setlocal enabledelayedexpansion

:: 获取 SSH 客户端 (Bitvise) 最新版本和下载链接
:: 固定下载链接，始终指向最新版本

set "SOFTWARE_NAME=SSH 客户端"
set "DOWNLOAD_URL=https://dl.bitvise.com/BvSshClient-Inst.exe"
set "VERSION_PAGE=https://bitvise.com/ssh-client-download"

:: 下载版本页面
"%WINBOX_CURL%" -s -k -o "%TEMP%\ssh_page.html" "%VERSION_PAGE%" 2>nul

set "VER=unknown"
if exist "%TEMP%\ssh_page.html" (
    :: 提取版本号
    :: HTML 格式: Current version: 9.65, size: 26.2 MB
    :: 先按冒号取第二段得到 " 9.65, size: 26.2 MB"，再按逗号取第一段得到 " 9.65"
    for /f "tokens=*" %%a in ('findstr /i /r "Current version.*[0-9]\.[0-9]" "%TEMP%\ssh_page.html" 2^>nul') do (
        set "LINE=%%a"
        for /f "tokens=2 delims=:" %%b in ("!LINE!") do (
            set "RAW=%%~b"
            for /f "tokens=1 delims=," %%c in ("!RAW!") do (
                set "VER=%%~c"
                set "VER=!VER: =!"
            )
        )
    )
    del /f /q "%TEMP%\ssh_page.html" >nul 2>&1
)

echo {"success": true, "name": "%SOFTWARE_NAME%", "version": "!VER!", "url": "%DOWNLOAD_URL%", "filename": "BvSshClient-Inst.exe", "architecture": "x86", "source": "%VERSION_PAGE%", "notes": "Bitvise SSH 客户端，固定下载链接始终指向最新版本。"}
exit /b 0
