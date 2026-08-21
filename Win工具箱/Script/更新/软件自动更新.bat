@echo off
chcp 936 >nul
set "pth=%userprofile%\Desktop"
CD /d "%pth%"
title %~n0 & color 0a
MODE con: COLS=60 lines=28
set date0=%date:~5,2%%date:~8,2%

copy /y %userprofile%\Downloads\软件下载%date0%\mpam*.exe  %pth% >nul 2>nul
if exist %pth%\mpam*.exe call %~dp0\更新病毒库.bat

copy /y %userprofile%\Downloads\软件下载%date0%\fg*.exe  %pth% >nul 2>nul
if exist %pth%\fg*.exe call %~dp0\更新自由门.bat

copy /y %userprofile%\Downloads\软件下载%date0%\u*.exe  %pth% >nul 2>nul
if exist %pth%\u*.exe call %~dp0\更新无界.bat

copy /y %userprofile%\Downloads\软件下载%date0%\geph-windows*.exe  %pth% >nul 2>nul
if exist %pth%\geph-windows*.exe call %~dp0\更新迷雾通.bat

copy /y %userprofile%\Downloads\软件下载%date0%\Xray-windows*.zip  %pth% >nul 2>nul
if exist %pth%\Xray-windows*.zip call %~dp0\更新xray内核.bat

copy /y %userprofile%\Downloads\软件下载%date0%\v2ray-windows*.zip  %pth% >nul 2>nul
if exist %pth%\v2ray-windows*.zip call %~dp0\更新v2ray内核

copy /y %userprofile%\Downloads\软件下载%date0%\v2rayN*.zip %pth% >nul 2>nul
if exist %pth%\v2rayN*Core*.zip call %~dp0\更新v2rayN.bat

copy /y %userprofile%\Downloads\软件下载%date0%\ssr-*.zip %pth% >nul 2>nul
if exist %pth%\ssr-*.zip call %~dp0\更新ssrot.bat

copy /y %userprofile%\Downloads\软件下载%date0%\naiveproxy*.zip  %pth% >nul 2>nul
if exist %pth%\naiveproxy*.zip call %~dp0\更新naive.bat

copy /y %userprofile%\Downloads\软件下载%date0%\gost-*.zip  %pth% >nul 2>nul
if exist %pth%\gost-*.zip call %~dp0\更新gost.bat

copy /y %userprofile%\Downloads\软件下载%date0%\tor-exp*.gz  %pth% >nul 2>nul
if exist %pth%\tor-exp*.gz call %~dp0\更新Tor内核.bat

copy /y %userprofile%\Downloads\软件下载%date0%\hysteria*.exe  %pth% >nul 2>nul
if exist %pth%\hysteria*.exe call %~dp0\更新hysteria.bat

copy /y %userprofile%\Downloads\软件下载%date0%\mihomo-*.zip  %pth% >nul 2>nul
if exist %pth%\mihomo-*.zip call %~dp0\更新Throne.bat

set "UPDATED_ANY="
set "THRONE_UPDATE_FAILED="
set "THRONE_SOURCE="
set "THRONE_STAGED="
set "THRONE_INVALID_ARCHIVE="
for /f "usebackq delims=" %%F in (`powershell.exe -NoProfile -Command "$arch=if($env:PROCESSOR_ARCHITEW6432 -or $env:PROCESSOR_ARCHITECTURE -match '^(AMD64|ARM64)$'){'64'}else{'32'};$i=@(Get-ChildItem -LiteralPath '%userprofile%\Downloads\软件下载%date0%' -File -Filter ('Throne-*-windows'+$arch+'.zip') -ErrorAction SilentlyContinue ^| Sort-Object LastWriteTimeUtc,FullName -Descending);if($i.Count){$i[0].FullName}"`) do if not defined THRONE_SOURCE set "THRONE_SOURCE=%%F"
if defined THRONE_SOURCE (
    for %%F in ("%THRONE_SOURCE%") do set "THRONE_STAGED=%pth%\%%~nxF"
    for %%Z in ("%THRONE_SOURCE%") do if %%~zZ LEQ 0 set "THRONE_INVALID_ARCHIVE=1"
    if defined THRONE_INVALID_ARCHIVE (
        set "UPDATED_ANY=1"
        set "THRONE_UPDATE_FAILED=1"
        echo Throne 压缩包无效：文件大小为 0，未执行更新："%THRONE_SOURCE%"
    ) else (
        copy /y "%THRONE_SOURCE%" "%THRONE_STAGED%" >nul 2>nul
        if errorlevel 1 (
            set "THRONE_UPDATE_FAILED=1"
        ) else (
            if exist "%THRONE_STAGED%" (
                for %%Z in ("%THRONE_STAGED%") do if %%~zZ GTR 0 (
                    set "UPDATED_ANY=1"
                    call "%~dp0更新Throne.bat" "%THRONE_STAGED%"
                    if errorlevel 1 set "THRONE_UPDATE_FAILED=1"
                )
            ) else set "THRONE_UPDATE_FAILED=1"
        )
    )
)
if defined THRONE_UPDATE_FAILED echo Throne 更新失败；已保留相关压缩包和诊断信息，其他更新继续执行。

if exist %pth%\simprox*.7z call %~dp0\更新simproxy.bat

copy /y %userprofile%\Downloads\软件下载%date0%\*tor-browser-windows*.exe  %pth% >nul 2>nul
if exist %pth%\*tor-browser-windows*.exe call %~dp0\Windows_Tor安装设置脚本.bat

copy /y %userprofile%\Downloads\软件下载%date0%\*firefox*esr*.exe  %pth% >nul 2>nul
if exist %pth%\*firefox*esr*.exe call %~dp0\Windows_火狐安装设置脚本.bat

copy /y %userprofile%\Downloads\软件下载%date0%\*sing-box*.zip  %pth% >nul 2>nul
if exist %pth%\*sing-box*.zip call %~dp0\更新sing-box.bat

copy /y %userprofile%\Downloads\软件下载%date0%\windows*.msu  %pth% >nul 2>nul
if exist %pth%\*.msu call %~dp0\补丁安装程序.bat

if not defined UPDATED_ANY (
    echo.
    echo 未找到需要更新的软件，5秒后自动退出
    echo.
    timeout /t 5
)
if defined THRONE_UPDATE_FAILED exit /b 1
exit /b 0