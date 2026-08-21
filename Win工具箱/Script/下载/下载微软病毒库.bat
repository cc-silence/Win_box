:: 更改下载地址。

:版本:03
@echo off & cd /d %~dp0
color 0a

SetLocal EnableDelayedExpansion
title %~n0 & color 0a
mode con cols=60 lines=20
%1 %2

set date0=%date:~5,2%%date:~8,2%
set thisMonth=00


:: 初始化检查
call :SelfCheck
:: 读取下载保存位置
for /f "tokens=1* delims==" %%D in ('type "%~dp0bin\config.ini"') do (
    if /i "%%D"=="downloadDir" set "downloadDir=%%~E"
    if /i "%%D"=="urlAntiMalware32" set "urlAntiMalware32=%%~E"
    if /i "%%D"=="urlAntiMalware64" set "urlAntiMalware64=%%~E"
)
if not defined downloadDir set "downloadDir=%userprofile%\Downloads\软件下载%date0%"
call set "downloadDir=%downloadDir%"
set "downloadDir=%downloadDir:"=%"
set "downloadDirResolved=%downloadDir%"
if not exist "%downloadDirResolved%\" md "%downloadDirResolved%" >nul 2>nul
if not exist "%downloadDirResolved%\" (
    echo 下载位置创建失败：%downloadDirResolved%
    pause
    exit
)

:: 初始化
set http_proxy=
set https_proxy=

set "downloadCurl=%~dp0bin\curl\curl.exe"
set "definitionResolver=%~dp0bin\curl\resolve_microsoft_definition_url.ps1"
call "%~dp0bin\direct_network_config.bat"
if errorlevel 1 (
    echo Direct-download network configuration is invalid. No download was started.
    pause
    exit /b 2
)
set "http_proxy=%DIRECT_PAGE_PROXY_URL%"
set itIsStop="echo. & echo.请按任意键返回... & pause >nul"
if defined PROCESSOR_ARCHITEW6432 (
    set "defaultDefinitionBit=64"
) else if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" (
    set "defaultDefinitionBit=64"
) else if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" (
    set "defaultDefinitionBit=64"
) else (
    set "defaultDefinitionBit=32"
)


:: #================ 病毒库 ====#
:AntiMalware
cls
echo.
if "%defaultDefinitionBit%"=="64" (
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
    if "%defaultDefinitionBit%"=="64" (call :AntiMalwareUpdate 32) else (call :AntiMalwareUpdate 64)
) else (
    call :AntiMalwareUpdate %defaultDefinitionBit%
)
exit /b %errorlevel%
:AntiMalwareUpdate

cls
echo. & echo. 开始下载 离线病毒库 x%~1 位 & echo.
call :ShowNetworkMode
ping 127.1 -n 2 >nul

:: 调用 wget 开始下载
if not exist "%~dp0%thisMonth%\" mkdir "%thisMonth%"
if not exist "%downloadCurl%" (
    echo Missing download tool: %downloadCurl%
    pause
    exit /b 1
)
if not exist "%definitionResolver%" (
    echo Missing definition URL resolver: %definitionResolver%
    pause
    exit /b 1
)
set "mpamFile=mpam-fe%~1.exe"
set "definitionArch=x86"
if "%~1"=="64" set "definitionArch=x64"
set "definitionResult=%TEMP%\winbox_definition_%RANDOM%%RANDOM%.txt"
if defined http_proxy (
    PowerShell.exe -NoProfile -ExecutionPolicy Bypass -File "%definitionResolver%" -CurlPath "%downloadCurl%" -Arch "%definitionArch%" -ProxyUrl "%http_proxy%" > "%definitionResult%" 2>&1
) else (
    PowerShell.exe -NoProfile -ExecutionPolicy Bypass -File "%definitionResolver%" -CurlPath "%downloadCurl%" -Arch "%definitionArch%" > "%definitionResult%" 2>&1
)
if errorlevel 1 (
    type "%definitionResult%"
    del "%definitionResult%" >nul 2>nul
    echo Microsoft definition URL resolution failed.
    pause
    exit /b 1
)
set /p "definitionUrl=" < "%definitionResult%"
del "%definitionResult%" >nul 2>nul
if not defined definitionUrl (
    echo Microsoft definition URL resolution returned an empty address.
    pause
    exit /b 1
)
PowerShell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\curl\download_with_progress.ps1" -CurlPath "%downloadCurl%" -Url "!definitionUrl!" -OutputPath "%~dp0%thisMonth%\!mpamFile!" -ProxyUrl "%http_proxy%"
if errorlevel 1 (
    echo Microsoft definition download failed.
    call :de
    pause
    exit /b 1
)
for %%F in ("%~dp0%thisMonth%\!mpamFile!") do if %%~zF LEQ 0 (
    echo Microsoft definition download is empty.
    call :de
    pause
    exit /b 1
)


if not exist "%downloadDirResolved%" md "%downloadDirResolved%" >nul
xcopy "%~dp0%thisMonth%\mpam-f*.exe" "%downloadDirResolved%\" /f /r /y >nul 2>nul

:: 后期检查
if "%~1"=="32" call :CheckDownload "mpam-fe32.exe"
if "%~1"=="64" call :CheckDownload "mpam-fe64.exe"

%itIsStop:"=%

::删除多余文件
pushd %~dp0
call :de
START "%downloadDirResolved%"
exit
:: #==== 病毒库 ======下载结束==========#


:: #========== 后期检查 ==========#
:CheckDownload

:: 检查文件下载是否完成
set fileName=
dir /b /a-d "%~dp0%thisMonth%\%~1" >nul 2>nul && (
	for /f "delims=" %%i in ('dir /b /a-d "%~dp0%thisMonth%\%~1"') do set fileName=%%~i
	call :SingleSoftSig "%~dp0%thisMonth%\!fileName!"
) || (
    call :de
	echo. & echo 未下载，请重新执行脚本下载！
	echo. & pause
	exit
)

goto :eof

:: #========== 检查结束 ==========#


:: #========== 检查单个软件数字签名 ==========#
:SingleSoftSig

PowerShell -Command "& { $host.UI.RawUI.BufferSize = new-object System.Management.Automation.Host.Size(100,40);$item = dir '%~1';Write-Host "`n正在检查 $($item.Name) 的数字签名...";$sig=Get-AuthenticodeSignature $item.FullName;if ( $sig.Status -eq 'Valid' ){Write-Host "`n此数字签名正常" -ForegroundColor Green;exit 0} else {Write-Host "`n此数字签名异常" -ForegroundColor Red;exit 1}}"

goto :eof
:: #=====  数字签名 ===== 检查结束 ==========#

:: #========== 原始文件删除 ==========#
:de

:: 删除多余文件
rd /s /q "%~dp0%thisMonth%" >nul 2>nul

goto :eof
:: #========== 文件删除除结束 ==========#



:: #============================== 子函数 ==============================#
:: #========== 初始化检查 ==========#
:SelfCheck

:: 检查 bin 文件夹是否存在
if not exist "%~dp0bin\" (
	echo. & echo.当前目录下缺少 bin 文件夹
	echo. & echo.请检查后再使用吧！
	echo. & pause & exit
)

:: 检查 config.ini 是否完整
for /f "tokens=1* delims==" %%A in ('type "%~dp0bin\config.ini"') do (
	if "%%~B"=="" (
		echo.
		echo.配置文件 config.ini 中的 %%A 未被填写
		echo. & echo.请填写后再使用吧！
		echo. & pause & exit
	)
)

:: 检查实际联网下载工具是否存在。
if not exist "%~dp0bin\curl\curl.exe" (
	echo. & echo.缺少 bin\curl 目录下的 curl.exe 软件
	echo. & echo.请检查后再使用吧！
	echo. & pause & exit
)

:: 获取系统版本
ver | find /i "6." >nul && if "%PROCESSOR_ARCHITECTURE%"=="AMD64" (set sysVer=8.1&set sysBit=64)
ver | find /i "6." >nul && if "%PROCESSOR_ARCHITECTURE%"=="x86" (set sysVer=8.1&set sysBit=32)
ver | find /i "10." >nul && if "%PROCESSOR_ARCHITECTURE%"=="AMD64" (set sysVer=10&set sysBit=64)
ver | find /i "10." >nul && if "%PROCESSOR_ARCHITECTURE%"=="x86" (set sysVer=10&set sysBit=32)

:: 随机获取浏览器指纹
set rand=
set userAgent=
set /a rand=(%random% %% 20)+1

(
echo."Mozilla/5.0 (Windows NT 10.0; WOW64; Trident/7.0; .NET4.0C; .NET4.0E; .NET CLR 2.0.50727; .NET CLR 3.0.30729; .NET CLR 3.5.30729; rv:11.0) like Gecko"
echo."Mozilla/5.0 (Windows NT 6.3; WOW64; Trident/7.0; Touch; rv:11.0) like Gecko"
echo."Mozilla/5.0 CK={} (Windows NT 6.1; WOW64; Trident/7.0; rv:11.0) like Gecko"
echo."Mozilla/5.0 (compatible; MSIE 10.0; Windows NT 10.0; WOW64; Trident/7.0; Sleipnir6/6.4.4; SleipnirSiteUpdates/6.4.4)"
echo."Mozilla/5.0 (Windows NT 6.1; rv:85.0) Gecko/20100101 Firefox/85.0"
echo."Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:85.0) Gecko/20100101 Firefox/85.0"
echo."Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/88.0.4324.41 Safari/537.36 Edg/88.0.705.22"
echo."Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/87.0.4280.88 Safari/537.36 Edg/87.0.664.60"
echo."Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/80.0.3987.107 Safari/537.36"
echo."Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/81.0.4044.138 Safari/537.36"
echo."Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/63.0.3239.26 Safari/537.36 Core/1.63.6788.400 QQBrowser/10.3.2843.400"
echo."Mozilla/5.0 (Windows NT 6.3; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/85.0.4183.121 Safari/537.36"
echo."Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/84.0.4147.135 Safari/537.36"
echo."Mozilla/5.0 (compatible; MSIE 9.0; Windows NT 6.1; WOW64; Trident/5.0; SLCC2; .NET CLR 2.0.50727; .NET CLR 3.5.30729; .NET CLR 3.0.30729; Media Center PC 6.0; Zune 4.0; InfoPath.3; MS-RTC LM 8; .NET4.0C; .NET4.0E)"
echo."Mozilla/5.0 (compatible; MSIE 10.0; Windows NT 6.2)"
echo."Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/70.0.3538.25 Safari/537.36 Core/1.70.3742.400 QQBrowser/10.5.3866.400"
echo."Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/90.0.4430.85 Safari/537.36 OPR/76.0.4017.94 (Edition utorrent)"
echo."Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4433.0 Safari/537.36"
echo."Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/90.0.4430.93 Safari/537.36 Vivaldi/3.7"
echo."Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/89.0.4389.114 Safari/537.36 Edg/89.0.774.75"
) | findstr /v /x /n "." | findstr /b /i "%rand%:" >"%temp%\_%rand%_"
for /f "tokens=1* delims=:" %%A in ('type "%temp%\_%rand%_"') do set userAgent=%%B
del /f /q "%temp%\_%rand%_" 2>nul


goto :eof
:: #===== 初始化检查 ===== 结束 ==========#

:eof

:: 作用：在清屏后的实际下载前重复显示本次网络模式。
:: 返回：无；只输出当前模式，不修改配置或环境变量。
:ShowNetworkMode
if /i "%DIRECT_PAGE_NETWORK_MODE%"=="proxy" (
    echo 当前网络：代理（%DIRECT_PAGE_PROXY_URL:http://=%）
) else (
    echo 当前网络：直连
)
goto :eof
