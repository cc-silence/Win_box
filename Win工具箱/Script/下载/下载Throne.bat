@echo off
chcp 936 >nul
setlocal EnableExtensions EnableDelayedExpansion
title 下载Throne
color 0a
mode con: cols=68 lines=28

:: 本脚本只下载压缩包，没有固定安装目录，因此检测的是 GitHub 最新发布版本。
:: 解析器通过 releases/latest 跳转获取版本，不使用 GitHub API，避免 API 限流。
set "SCRIPT_DIR=%~dp0"
set "CONFIG_FILE=%SCRIPT_DIR%bin\config.ini"
set "CURL_PATH=%SCRIPT_DIR%bin\curl\curl.exe"
set "DOWNLOADER=%SCRIPT_DIR%bin\curl\download_with_progress.ps1"
set "RESOLVER=%SCRIPT_DIR%bin\curl\resolve_throne_release.ps1"
set "RESULT_FILE=%TEMP%\winbox_throne_%RANDOM%%RANDOM%.txt"
set "http_proxy="
set "proxy_host="
set "proxy_port="
set "date0=%date:~5,2%%date:~8,2%"

if /i "%~1"=="--self-test" (
    if not exist "%CURL_PATH%" exit /b 1
    if not exist "%DOWNLOADER%" exit /b 1
    if not exist "%RESOLVER%" exit /b 1
    echo SELF_TEST_OK=Throne
    exit /b 0
)

if not exist "%CURL_PATH%" goto :missing_component
if not exist "%DOWNLOADER%" goto :missing_component
if not exist "%RESOLVER%" goto :missing_component

set "downloadDir="
if exist "%CONFIG_FILE%" (
    for /f "tokens=1* delims==" %%A in ('type "%CONFIG_FILE%"') do if /i "%%A"=="downloadDir" set "downloadDir=%%~B"
    for /f "tokens=1-3 delims==:" %%A in ('type "%CONFIG_FILE%"') do if /i "%%A"=="http" ( set "proxy_host=%%~B" & set "proxy_port=%%~C" )
)
if not defined downloadDir set "downloadDir=%USERPROFILE%\Downloads\软件下载%date0%"
call set "downloadDir=%downloadDir%"
set "downloadDir=%downloadDir:"=%"
if defined proxy_host if defined proxy_port set "http_proxy=http://%proxy_host%:%proxy_port%"

if defined PROCESSOR_ARCHITEW6432 (
    set "ARCH_SUFFIX=64"
) else if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" (
    set "ARCH_SUFFIX=64"
) else if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" (
    set "ARCH_SUFFIX=64"
) else (
    set "ARCH_SUFFIX=32"
)


:confirm_architecture
echo.
if "%ARCH_SUFFIX%"=="64" (
    echo 当前系统：64 位
    echo 默认下载：64 位版本
    echo 按 Y 下载 64 位版本；按 N 下载 32 位版本
) else (
    echo 当前系统：32 位
    echo 默认下载：32 位版本
    echo 按 Y 下载 32 位版本；按 N 下载 64 位版本
)
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "10秒后自动开始下载当前系统位数版本" -DefaultChoice Y -Seconds 10
if errorlevel 1 (
    if "%ARCH_SUFFIX%"=="64" (set "ARCH_SUFFIX=32") else (set "ARCH_SUFFIX=64")
)
goto :resolve_release
:resolve_release
cls
echo.
echo 正在检测 Throne 最新版本，请稍候...
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%RESOLVER%" -CurlPath "%CURL_PATH%" -ArchSuffix "%ARCH_SUFFIX%" -ProxyUrl "%http_proxy%" > "%RESULT_FILE%" 2>&1
if errorlevel 1 goto :resolve_failed
for /f "usebackq tokens=1,2 delims=|" %%A in ("%RESULT_FILE%") do ( set "tag=%%A" & set "downloadUrl=%%B" )
del "%RESULT_FILE%" >nul 2>nul
if not defined tag goto :resolve_failed
if /i not "!downloadUrl:~0,8!"=="https://" goto :resolve_failed
for %%I in ("!downloadUrl!") do set "assetName=%%~nxI"
if not defined assetName goto :resolve_failed

set "outputPath=%downloadDir%\%assetName%"
set "partialPath=%outputPath%.part"
cls
echo.
echo 检测到 Throne 最新版本：%tag%
echo 系统架构：%ARCH_SUFFIX% 位
echo 下载文件：%assetName%
echo 保存位置：%downloadDir%
if defined http_proxy (echo 网络方式：代理 %http_proxy%) else (echo 网络方式：直连)
echo.

if exist "%outputPath%" (
    echo 下载目录中已存在该版本文件。
    "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否删除已有文件并重新下载" -DefaultChoice Y -Seconds 10
    if errorlevel 1 exit /b 0
    del /f /q "%outputPath%" >nul 2>nul
    if exist "%outputPath%" goto :existing_file_failed
) else (
    "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否下载此版本" -DefaultChoice Y -Seconds 10
    if errorlevel 1 exit /b 0
)

if not exist "%downloadDir%" md "%downloadDir%" >nul 2>nul
if not exist "%downloadDir%" goto :directory_failed

echo.
echo 正在下载，下载进度和速度将显示在下方。中断后再次运行可继续下载。
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%DOWNLOADER%" -CurlPath "%CURL_PATH%" -Url "%downloadUrl%" -OutputPath "%partialPath%" -ProxyUrl "%http_proxy%"
if errorlevel 1 goto :download_failed

move /y "%partialPath%" "%outputPath%" >nul
if errorlevel 1 goto :finalize_failed
echo.
echo 下载完成，文件已保存到：%outputPath%
pause
exit /b 0

:missing_component
echo 缺少下载组件。
echo 请确认以下文件存在：%CURL_PATH%
echo 请确认下载脚本目录未被删除或隔离。
pause
exit /b 1

:resolve_failed
echo Throne 最新版本检测失败。
echo 请检查网络、代理设置和 GitHub 连接后重试。
if exist "%RESULT_FILE%" type "%RESULT_FILE%"
del "%RESULT_FILE%" >nul 2>nul
pause
exit /b 1

:directory_failed
echo 下载位置创建失败：%downloadDir%
echo 请检查目录是否存在、路径是否合法以及当前账户是否有写入权限。
pause
exit /b 1

:existing_file_failed
echo 无法删除已有下载文件：%outputPath%
echo 请关闭正在占用该文件的程序，或手动删除后重试。
pause
exit /b 1

:download_failed
echo 下载失败，未完成文件会保留，下次运行可继续下载。
echo 请检查网络、代理设置和磁盘空间后重试。
pause
exit /b 1

:finalize_failed
echo 下载完成，但无法将临时文件改名为最终文件。
echo 请检查目标目录中的同名文件和写入权限。
pause
exit /b 1
