@echo off
chcp 936 >nul
setlocal EnableExtensions EnableDelayedExpansion
title 下载VirtualBox 7.0
color 0a
mode con: cols=68 lines=28

:: 每次从 VirtualBox 7.0 官方发布页检测最新 Windows 安装包和扩展包。
:: 检测完成后必须由用户确认，不能在未确认时自动下载。

set "SCRIPT_DIR=%~dp0"
set "DOWNLOAD_CONFIG=%SCRIPT_DIR%bin\config.ini"
set "CURL_PATH=%SCRIPT_DIR%bin\curl\curl.exe"
set "DOWNLOADER=%SCRIPT_DIR%bin\curl\download_with_progress.ps1"
set "RESOLVER=%SCRIPT_DIR%bin\curl\resolve_vbox7_release.ps1"
set "RESULT_FILE=%TEMP%\winbox_vbox7_%RANDOM%%RANDOM%.txt"
set "http_proxy="
set "date0=%date:~5,2%%date:~8,2%"

if /i "%~1"=="--self-test" (
    if not exist "%CURL_PATH%" exit /b 1
    if not exist "%DOWNLOADER%" exit /b 1
    if not exist "%RESOLVER%" exit /b 1
    echo SELF_TEST_OK=VirtualBox7
    exit /b 0
)

if not exist "%CURL_PATH%" goto :missing_component
if not exist "%DOWNLOADER%" goto :missing_component
if not exist "%RESOLVER%" goto :missing_component

set "downloadDir="
if exist "%DOWNLOAD_CONFIG%" for /f "tokens=1* delims==" %%A in ('type "%DOWNLOAD_CONFIG%"') do if /i "%%A"=="downloadDir" set "downloadDir=%%~B"
if not defined downloadDir set "downloadDir=%USERPROFILE%\Downloads\软件下载%date0%"
call set "downloadDir=%downloadDir%"
set "downloadDir=%downloadDir:"=%"

:: 直连页网络开关是唯一代理来源，关闭后不继承系统代理。
call "%SCRIPT_DIR%bin\direct_network_config.bat"
if errorlevel 1 goto :network_config_failed
set "http_proxy=%DIRECT_PAGE_PROXY_URL%"

if /i "%DIRECT_PAGE_NETWORK_MODE%"=="proxy" (
    echo 当前网络：代理（%DIRECT_PAGE_PROXY_URL:http://=%）
) else (
    echo 当前网络：直连
)

cls
echo.
echo 正在检测 VirtualBox 7.0 最新版本，请稍候...
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%RESOLVER%" -CurlPath "%CURL_PATH%" -ProxyUrl "%http_proxy%" > "%RESULT_FILE%" 2>&1
if errorlevel 1 goto :resolve_failed
for /f "usebackq tokens=1-3 delims=|" %%A in ("%RESULT_FILE%") do ( set "version=%%A" & set "installerUrl=%%B" & set "extpackUrl=%%C" )
if not defined version goto :resolve_failed
if /i not "!installerUrl:~0,8!"=="https://" goto :resolve_failed
if /i not "!extpackUrl:~0,8!"=="https://" goto :resolve_failed
for %%I in ("!installerUrl!") do set "installerName=%%~nxI"
for %%I in ("!extpackUrl!") do set "extpackName=%%~nxI"
if not defined installerName goto :resolve_failed
if not defined extpackName goto :resolve_failed
cls
echo.
echo 检测到 VirtualBox 7.0 最新版本：%version%
echo 安装包：%installerName%
echo 扩展包：%extpackName%
echo 保存位置：%downloadDir%
if /i "%DIRECT_PAGE_NETWORK_MODE%"=="proxy" (echo 网络方式：代理 %DIRECT_PAGE_PROXY_URL%) else (echo 网络方式：直连)
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否下载此版本的 VirtualBox 安装包和扩展包" -DefaultChoice Y -Seconds 10
if errorlevel 1 exit /b 0

if not exist "%downloadDir%" md "%downloadDir%" >nul 2>nul
if not exist "%downloadDir%" goto :directory_failed

call :DownloadPackage "VirtualBox 安装包" "%installerUrl%" "%installerName%"
if errorlevel 1 goto :download_failed
call :VerifyInstaller "%downloadDir%\%installerName%"
if errorlevel 1 goto :signature_failed
call :DownloadPackage "VirtualBox 扩展包" "%extpackUrl%" "%extpackName%"
if errorlevel 1 goto :download_failed

del "%RESULT_FILE%" >nul 2>nul
echo.
echo 下载完成，文件已保存到：%downloadDir%
pause
exit /b 0

:DownloadPackage
set "packageLabel=%~1"
set "packageUrl=%~2"
set "packageName=%~3"
set "outputPath=%downloadDir%\%packageName%"
set "partialPath=%outputPath%.part"
if exist "%outputPath%" (
    echo %packageLabel% 已存在，跳过下载：%outputPath%
    exit /b 0
)
echo 正在下载 %packageLabel%：%packageName%
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%DOWNLOADER%" -CurlPath "%CURL_PATH%" -Url "%packageUrl%" -OutputPath "%partialPath%" -ProxyUrl "%http_proxy%"
if errorlevel 1 exit /b 1
move /y "%partialPath%" "%outputPath%" >nul
if errorlevel 1 exit /b 1
exit /b 0

:VerifyInstaller
PowerShell -NoProfile -Command "$sig=Get-AuthenticodeSignature -LiteralPath '%~1'; if ($sig.Status -eq 'Valid') { exit 0 } exit 1"
exit /b %errorlevel%

:missing_component
echo 缺少下载组件。
echo 请确认 curl、版本检测脚本和下载进度脚本均未被删除或隔离。
goto :failed
:network_config_failed
echo 直连下载网络配置无效，未开始下载。
echo 请检查下载页代理开关、代理地址和端口。
goto :failed
:resolve_failed
echo VirtualBox 7.0 最新版本检测失败。
echo 请检查网络、代理设置和 VirtualBox 官网连接后重试。
type "%RESULT_FILE%"
goto :failed
:directory_failed
echo 下载位置创建失败：%downloadDir%
echo 请检查路径是否合法以及当前账户是否有写入权限。
goto :failed
:download_failed
echo 下载失败，未完成文件会保留，下次运行可继续下载。
echo 请检查网络、代理设置和磁盘空间后重试。
goto :failed
:signature_failed
echo VirtualBox 安装包签名验证失败，文件已保留供排查。
echo 请勿运行该安装包；请检查网络、系统证书和下载文件后重试。
:failed
del "%RESULT_FILE%" >nul 2>nul
pause
exit /b 1
