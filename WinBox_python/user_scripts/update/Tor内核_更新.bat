@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
if /i "%~1"=="--winbox-self-test" (
    if exist "%~dp0..\..\bin\7zip\7z.exe" (
        echo {"success":true,"self_test":true}
        exit /b 0
    )
    echo {"success":false,"error":"WinBox bundled 7-Zip is missing"}
    exit /b 1
)
title Tor 内核更新

:: ===== 参数 =====
:: %1 = 下载包路径
set "ARCHIVE=%~1"
set "WINBOX_WORK_DIR=%~5"
if "!WINBOX_WORK_DIR!"=="." set "WINBOX_WORK_DIR="
if not defined WINBOX_WORK_DIR set "WINBOX_WORK_DIR=%TEMP%\WinBox_Tor_%RANDOM%%RANDOM%"
if not exist "!WINBOX_WORK_DIR!\" md "!WINBOX_WORK_DIR!" >nul 2>nul
if not exist "!WINBOX_WORK_DIR!\" ( echo WinBox update workspace unavailable: !WINBOX_WORK_DIR! & exit /b 1 )
call :find7z

echo.
echo ===== Tor 内核更新脚本 v3 =====
echo 压缩包路径: "%ARCHIVE%"

if not defined ARCHIVE (
    echo {"success":false,"error":"未指定压缩包路径"}
    timeout /t 10 >nul
    exit /b 1
)
if not exist "%ARCHIVE%" (
    echo {"success":false,"error":"压缩包不存在：%ARCHIVE%"}
    timeout /t 15 >nul
    exit /b 1
)

:: 显示文件信息
for %%i in ("%ARCHIVE%") do set "ARCHIVE_SIZE=%%~zi"
echo 压缩包大小: %ARCHIVE_SIZE% 字节

:: 检查文件头部（gzip 文件应该以 1F 8B 开头）
echo 文件头部（十六进制）:
certutil.exe -encodehex "%ARCHIVE%" "!WINBOX_WORK_DIR!\tor_hex.txt" 4 >nul 2>nul
if exist "!WINBOX_WORK_DIR!\tor_hex.txt" (
    for /f "usebackq delims=" %%a in ("!WINBOX_WORK_DIR!\tor_hex.txt") do (
        echo   %%a
        goto :HEX_DONE
    )
)
:HEX_DONE
del /f /q "!WINBOX_WORK_DIR!\tor_hex.txt" >nul 2>nul

:: ===== 列出归档内容 =====
echo.
echo 归档内容列表:
echo --- tar.exe 列表 ---
tar -tzf "%ARCHIVE%" 2>nul
if errorlevel 1 (
    echo tar.exe 不可用，尝试 7z 列表...
    if defined SEVEN_ZIP (
        "!SEVEN_ZIP!" l "%ARCHIVE%" 2>nul | findstr /i "tor\|Data\|geoip"
    ) else (
        echo 无法列出归档内容。
        echo 尝试直接解压...
    )
)

:: ===== 设置临时目录 =====
set "EXTRACT_DIR=!WINBOX_WORK_DIR!\tor_kernel"
echo.
echo 解压到: "%EXTRACT_DIR%"
if exist "%EXTRACT_DIR%" rd /s /q "%EXTRACT_DIR%" >nul 2>nul
md "%EXTRACT_DIR%" 2>nul
if not exist "%EXTRACT_DIR%\" (
    echo {"success":false,"error":"无法创建临时目录：%EXTRACT_DIR%"}
    timeout /t 15 >nul
    exit /b 1
)

:: ===== 解压 =====
echo.
echo 正在解压...

:: 优先使用 7-Zip
set "EXTRACT_OK="
if defined SEVEN_ZIP (
    echo 方法1: 7-Zip...
    "!SEVEN_ZIP!" x -y "%ARCHIVE%" -o"%EXTRACT_DIR%"
    if !errorlevel! equ 0 (
        set "EXTRACT_OK=1"
        :: 如果有 .tar 中间文件，继续解压
        if exist "%EXTRACT_DIR%\*.tar" (
            echo 发现 .tar 中间文件，继续解压...
            for %%f in ("%EXTRACT_DIR%\*.tar") do (
                "!SEVEN_ZIP!" x -y "%%f" -o"%EXTRACT_DIR%"
                if !errorlevel! equ 0 (
                    del /f /q "%%f" >nul 2>nul
                )
            )
        )
    ) else (
        echo 7-Zip 失败。
    )
)

if not defined EXTRACT_OK (
    echo 方法2: tar.exe...
    where tar >nul 2>nul
    if !errorlevel! equ 0 (
        tar -xzf "%ARCHIVE%" -C "%EXTRACT_DIR%"
        if !errorlevel! equ 0 (
            set "EXTRACT_OK=1"
        ) else (
            echo tar.exe 失败。
        )
    ) else (
        echo tar.exe 不可用。
    )
)

if not defined EXTRACT_OK (
    echo.
    echo *** 所有解压方法均失败 ***
    rd /s /q "%EXTRACT_DIR%" >nul 2>nul
    echo {"success":false,"error":"解压失败，请检查是否安装了 7-Zip"}
    timeout /t 15 >nul
    exit /b 1
)

echo 解压完成。

:: ===== 列出解压目录 =====
echo.
echo 解压目录内容:
dir "%EXTRACT_DIR%" /s /b /a-d 2>nul
echo.
dir "%EXTRACT_DIR%" /b /ad 2>nul

:: ===== 查找 tor.exe（递归搜索，不限目录层级） =====
set "TOR_EXE="
for /r "%EXTRACT_DIR%" %%f in (tor.exe) do if exist "%%f" set "TOR_EXE=%%f"
if defined TOR_EXE (
    echo 找到 tor.exe: "!TOR_EXE!"
) else (
    echo.
    echo *** 未找到 tor.exe ***
    dir "%EXTRACT_DIR%" /s /b /a-d 2>nul
    echo.
    rd /s /q "%EXTRACT_DIR%" >nul 2>nul
    echo {"success":false,"error":"解压内容中未找到 Tor 内核"}
    timeout /t 30 >nul
    exit /b 1
)

:: 确定 Tor 目录和 Data 目录
for %%i in ("!TOR_EXE!") do set "SRC_TOR=%%~dpi"
if "!SRC_TOR:~-1!"=="\" set "SRC_TOR=!SRC_TOR:~0,-1!"
echo Tor 目录: "!SRC_TOR!"

:: Data 目录通常与 Tor 目录同级
set "SRC_DATA=!SRC_TOR!\..\Data"
if not exist "!SRC_DATA!\" (
    set "SRC_DATA=!SRC_TOR!\..\data"
)
if not exist "!SRC_DATA!\" (
    echo 未找到 Data 目录，使用 Tor 目录代替。
    set "SRC_DATA=!SRC_TOR!"
)
echo Data 目录: "!SRC_DATA!"

:: ===== 关闭相关进程 =====
echo.
echo 正在关闭相关进程...
taskkill /f /im tor.exe >nul 2>nul
taskkill /f /im tormanager.exe >nul 2>nul
taskkill /f /im polipo.exe >nul 2>nul
taskkill /f /im privoxy.exe >nul 2>nul
echo 进程清理完成。

:: ===== 更新 SimProxy =====
echo.
if exist "C:\Software\simproxy\simproxy.exe" (
    echo 更新 SimProxy...
    if exist "C:\software\simproxy\proxy\tor\tor" rd /s /q "C:\software\simproxy\proxy\tor\tor" >nul 2>nul
    if exist "C:\software\simproxy\proxy\tor\data" rd /s /q "C:\software\simproxy\proxy\tor\data" >nul 2>nul
    md "C:\software\simproxy\proxy\tor\tor" >nul 2>nul
    md "C:\software\simproxy\proxy\tor\data" >nul 2>nul
    xcopy "!SRC_TOR!\*.*" "C:\software\simproxy\proxy\tor\tor" /y /e >nul 2>nul
    xcopy "!SRC_DATA!\*.*" "C:\software\simproxy\proxy\tor\data" /y /e >nul 2>nul
    echo SimProxy 更新完成。
) else (
    echo SimProxy 未安装，跳过。
)

:: ===== 更新 TorManager =====
echo.
set "TM_DIR="
for /d %%d in ("C:\software\tormanager*") do set "TM_DIR=%%d"
if defined TM_DIR (
    echo 找到 TorManager: "!TM_DIR!"
    ren "!TM_DIR!" tormanager >nul 2>nul
    set "TM_DIR=C:\software\tormanager"

    if exist "!TM_DIR!\unicodedata.pyd" (
        echo 新版更新...
        del /f /q "!TM_DIR!\tor\*.dll" >nul 2>nul
        del /f /q "!TM_DIR!\tor\*.exe" >nul 2>nul
        if exist "!TM_DIR!\tor\pluggable_transports" rd /s /q "!TM_DIR!\tor\pluggable_transports" >nul 2>nul
        md "!TM_DIR!\tor" >nul 2>nul
        xcopy "!SRC_TOR!\*.*" "!TM_DIR!\tor" /y /e >nul 2>nul
        xcopy "!SRC_DATA!\*.*" "!TM_DIR!\tor" /y /e >nul 2>nul
    )

    if exist "!TM_DIR!\tormanager.exe" (
        echo 旧版更新...
        del /f /q "!TM_DIR!\App\*.dll" >nul 2>nul
        del /f /q "!TM_DIR!\App\tor*.exe" >nul 2>nul
        del /f /q "!TM_DIR!\App\priv*.exe" >nul 2>nul
        if exist "!TM_DIR!\App\pluggable_transports" rd /s /q "!TM_DIR!\App\pluggable_transports" >nul 2>nul
        rd /s /q "%APPDATA%\Tor" >nul 2>nul
        md "!TM_DIR!\App" >nul 2>nul
        xcopy "!SRC_TOR!\*.*" "!TM_DIR!\App" /y /e >nul 2>nul
        if exist "!SRC_DATA!\geoip" (
            if not exist "!TM_DIR!\Data\Tor" md "!TM_DIR!\Data\Tor" >nul 2>nul
            copy /y "!SRC_DATA!\geoip" "!TM_DIR!\Data\Tor\geoip" >nul 2>nul
        )
    )

    if exist "!SRC_DATA!\geoip6" (
        if not exist "%APPDATA%\Tor" md "%APPDATA%\Tor" >nul 2>nul
        copy /y "!SRC_DATA!\geoip6" "%APPDATA%\Tor\geoip6" >nul 2>nul
    )

    echo TorManager 更新完成。
) else (
    echo TorManager 未安装，跳过。
)

:: ===== 清理 =====
rd /s /q %EXTRACT_DIR% >nul 2>nul
echo 临时目录已清理

:: ===== 结束 =====
echo.
echo ===== Tor 内核更新完成 =====
:find7z
set "SEVEN_ZIP="
if exist "%~dp0..\..\bin\7zip\7z.exe" set "SEVEN_ZIP=%~dp0..\..\bin\7zip\7z.exe"
if not defined SEVEN_ZIP for /f "delims=" %%Z in ('where 7z.exe 2^>nul') do if not defined SEVEN_ZIP set "SEVEN_ZIP=%%Z"
goto :eof

exit /b 0
