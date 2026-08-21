@echo off
chcp 936 >nul
setlocal EnableExtensions EnableDelayedExpansion
set "PRODUCT=%~1"
set "ARCH=%~2"
title 下载%PRODUCT%
color 0a
mode con: cols=68 lines=28
set "SCRIPT_DIR=%~dp0..\"
set "DOWNLOAD_CONFIG=%~dp0config.ini"
set "CURL_PATH=%~dp0curl\curl.exe"
set "DOWNLOADER=%~dp0curl\download_with_progress.ps1"
set "RESOLVER=%~dp0curl\resolve_official_installer.ps1"
set "RESULT_FILE=%TEMP%\winbox_installer_%RANDOM%%RANDOM%.txt"
set "http_proxy="
set "date0=%date:~5,2%%date:~8,2%"
if /i "%~3"=="--self-test" ( echo SELF_TEST_OK=%PRODUCT% %ARCH% & exit /b 0 )
if /i not "%PRODUCT%"=="FDM" if /i not "%PRODUCT%"=="IDM" goto :usage
if /i not "%ARCH%"=="x64" if /i not "%ARCH%"=="x86" goto :usage
if not exist "%CURL_PATH%" goto :missing
if not exist "%DOWNLOADER%" goto :missing
if not exist "%RESOLVER%" goto :missing
set "downloadDir="
if exist "%DOWNLOAD_CONFIG%" for /f "tokens=1* delims==" %%A in ('type "%DOWNLOAD_CONFIG%"') do if /i "%%A"=="downloadDir" set "downloadDir=%%~B"
if not defined downloadDir set "downloadDir=%USERPROFILE%\Downloads\软件下载%date0%"
call set "downloadDir=%downloadDir%"
set "downloadDir=%downloadDir:"=%"
:: 网络通道：FDM 在代理界面只走 bin\config.ini 的 http= 代理（FORCE_PROXY=1）；
:: 直连界面的下载继续按 config-NW.ini 直连/代理开关执行。
if defined FORCE_PROXY (
    call :load_forced_proxy
    if errorlevel 1 goto :network_config_failed
) else (
    rem 直连页网络开关是唯一代理来源，关闭后不继承系统代理。
    call "%~dp0direct_network_config.bat"
    if errorlevel 1 goto :network_config_failed
)
set "http_proxy=%DIRECT_PAGE_PROXY_URL%"
cls
echo.
echo 正在检测 %PRODUCT% 最新官方安装包，请稍候...
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%RESOLVER%" -Product "%PRODUCT%" -CurlPath "%CURL_PATH%" -Arch "%ARCH%" -ProxyUrl "%http_proxy%" > "%RESULT_FILE%" 2>&1
if errorlevel 1 goto :resolve_failed
for /f "usebackq tokens=1-3 delims=|" %%A in ("%RESULT_FILE%") do ( set "version=%%A" & set "downloadUrl=%%B" & set "channel=%%C" )
if not defined version goto :resolve_failed
if /i not "!downloadUrl:~0,8!"=="https://" goto :resolve_failed
for %%I in ("!downloadUrl!") do set "fileName=%%~nxI"
if not defined fileName goto :resolve_failed
set "outputPath=%downloadDir%\%fileName%"
set "partialPath=%outputPath%.part"
cls
echo.
echo 检测到 %PRODUCT% 最新版本：%version%
echo 安装包文件：%fileName%
echo 保存位置：%downloadDir%
if /i "%DIRECT_PAGE_NETWORK_MODE%"=="proxy" (echo 网络方式：代理 %DIRECT_PAGE_PROXY_URL%) else (echo 网络方式：直连)
echo.
if exist "%outputPath%" (
    echo 下载目录中已存在该版本安装包。
    "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0confirm_with_countdown.ps1" -Message "是否删除已有文件并重新下载" -DefaultChoice Y -Seconds 10
    if errorlevel 1 exit /b 0
    del /f /q "%outputPath%" >nul 2>nul
    if exist "%outputPath%" goto :existing_file_failed
) else (
    "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0confirm_with_countdown.ps1" -Message "是否下载此版本的 %PRODUCT% 安装包" -DefaultChoice Y -Seconds 10
    if errorlevel 1 exit /b 0
)
if not exist "%downloadDir%" md "%downloadDir%" >nul 2>nul
if not exist "%downloadDir%" goto :directory_failed
echo.
echo 正在下载，下载进度和速度将显示在下方。中断后再次运行可继续下载。
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%DOWNLOADER%" -CurlPath "%CURL_PATH%" -Url "%downloadUrl%" -OutputPath "%partialPath%" -ProxyUrl "%http_proxy%"
if errorlevel 1 goto :download_failed
move /y "%partialPath%" "%outputPath%" >nul
if errorlevel 1 goto :download_failed
rem FORCE_PROXY（FDM 代理下载）跳过签名验证：签名校验需访问证书吊销列表，
rem 本进程代理不覆盖该查询，容易误判失败。
if not defined FORCE_PROXY (
PowerShell -NoProfile -Command "$sig=Get-AuthenticodeSignature -LiteralPath '%outputPath%'; if ($sig.Status -eq 'Valid') { exit 0 } exit 1"
if errorlevel 1 goto :signature_failed
)
:complete
del "%RESULT_FILE%" >nul 2>nul
echo.
echo 下载完成，文件已保存到：%outputPath%
pause
exit /b 0
:usage
echo 调用参数错误：download_official_installer.bat ^<FDM^|IDM^> ^<x64^|x86^>
exit /b 2
:missing
echo 缺少下载组件。
echo 请确认 curl、版本检测脚本和下载进度脚本均未被删除或隔离。
goto :failed
:load_forced_proxy
rem 专门给代理界面下载软件（FDM）用：从 bin\config.ini 读取 http=IP:端口，
rem 作为本次下载的唯一网络通道，失败即终止，绝不回退直连。
rem 输入：依赖 bin\config.ini 的 http 项；返回：成功 0，配置缺失或无效 2。
rem 副作用：设置 DIRECT_PAGE_NETWORK_MODE / DIRECT_PAGE_PROXY_URL，不修改配置文件。
set "PROXY_ENDPOINT="
if exist "%DOWNLOAD_CONFIG%" for /f "usebackq tokens=1* delims==" %%A in ("%DOWNLOAD_CONFIG%") do (
    if /i "%%~A"=="http" set "PROXY_ENDPOINT=%%~B"
)
if not defined PROXY_ENDPOINT exit /b 2
for /f "tokens=1,2 delims=:" %%A in ("%PROXY_ENDPOINT%") do (
    set "PROXY_HOST=%%A"
    set "PROXY_PORT=%%B"
)
if not defined PROXY_HOST exit /b 2
if not defined PROXY_PORT exit /b 2
echo(%PROXY_HOST%| findstr /r /x "[0-9][0-9.]*" >nul || exit /b 2
echo(%PROXY_PORT%| findstr /r /x "[0-9][0-9]*" >nul || exit /b 2
set /a PROXY_PORT_NUM=%PROXY_PORT% >nul 2>nul
if not defined PROXY_PORT_NUM exit /b 2
if %PROXY_PORT_NUM% LEQ 0 exit /b 2
if %PROXY_PORT_NUM% GTR 65535 exit /b 2
set "DIRECT_PAGE_NETWORK_MODE=proxy"
set "DIRECT_PAGE_PROXY_URL=http://%PROXY_HOST%:%PROXY_PORT_NUM%"
exit /b 0

:network_config_failed
echo 直连下载网络配置无效，未开始下载。
echo 请检查下载页代理开关、代理地址和端口。
goto :failed
:resolve_failed
echo %PRODUCT% 最新官方安装包检测失败。
echo 请检查网络、代理设置和官网连接后重试。
type "%RESULT_FILE%"
goto :failed
:directory_failed
echo 下载位置创建失败：%downloadDir%
echo 请检查路径是否合法以及当前账户是否有写入权限。
goto :failed
:existing_file_failed
echo 无法删除已有安装包：%outputPath%
echo 请关闭正在占用该文件的程序，或手动删除后重试。
goto :failed
:download_failed
echo 下载失败，未完成文件会保留，下次运行可继续下载。
echo 请检查网络、代理设置和磁盘空间后重试。
goto :failed
:signature_failed
echo 安装包签名验证失败，文件已保留供排查。
echo 请勿运行该安装包；请检查网络、系统证书和下载文件后重试。
:failed
del "%RESULT_FILE%" >nul 2>nul
pause
exit /b 1
