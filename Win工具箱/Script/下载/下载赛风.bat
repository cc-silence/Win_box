:版本:01
@echo off & cd /d "%~dp0"
if /i "%~1"=="--self-test" goto :ParserSelfTest

SetLocal EnableDelayedExpansion
title %~n0 & color 0a
%1 %2

set date0=%date:~5,2%%date:~8,2%
set thisMonth=00

:: 初始化检查
call :SelfCheck
for %%F in ("%~dp0bin\resolve_official_download.ps1" "%~dp0bin\confirm_with_countdown.ps1" "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe") do if not exist "%%~F" (
    echo 缺少下载依赖：%%~F
    pause
    exit /b 1
)
:: 读取下载保存位置
for /f "tokens=1* delims==" %%D in ('type "%~dp0bin\config.ini"') do if /i "%%D"=="downloadDir" set "downloadDir=%%~E"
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

:: 读取配置并赋予变量
for /f "tokens=1* delims==" %%A in ('type "%~dp0bin\config.ini"') do set "%%A=%%~B"

:: 定义 wget 路径变量
set proxyWget="%~dp0bin\proxy\wget.exe"



title %~n0

MODE con: COLS=60 lines=28
:: 初始化
set http_proxy=
set https_proxy=

call :psiphon

exit

:: #========== 下载 psiphon ==========#
:psiphon
:: 设置代理
call :SetProxy
cls

:: 获取自由门最新版本号
call :psiphonVersion
if errorlevel 1 exit /b 1

ping 127.1 -n 2 >nul
cls
echo.

set "urlpsiphon=%download_url%"

:: 调用 wget 开始下载
if not exist "%~dp0%thisMonth%\" mkdir "%thisMonth%"
%proxyWget% -c -P"%~dp0%thisMonth%" --user-agent=%userAgent% --tries=10 %urlpsiphon% --no-check-certificate
if errorlevel 1 goto :DownloadFailed
for %%F in ("%urlpsiphon%") do set "artifactName=%%~nxF"
set "stageFile=%~dp0%thisMonth%\%artifactName%"
if not exist "%stageFile%" goto :DownloadFailed
for %%F in ("%stageFile%") do if %%~zF LEQ 0 goto :DownloadFailed

if not exist "%downloadDirResolved%" md "%downloadDirResolved%" >nul
xcopy "%stageFile%" "%downloadDirResolved%\" /f /r /y >nul 2>nul
if errorlevel 1 goto :DownloadFailed
set "finalFile=%downloadDirResolved%\%artifactName%"
if not exist "%finalFile%" goto :DownloadFailed
for %%F in ("%finalFile%") do if %%~zF LEQ 0 goto :DownloadFailed

:: 检查数字签名
call :CheckDownload "psiphon*.exe"
if errorlevel 1 goto :SignatureFailed

echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "下载完成，数字签名验证正常，窗口将在 10 秒后关闭" -Seconds 10 -CountdownOnly

::删除多余文件
call :de

exit
:: #===== 赛风===== 下载结束 ==========#



:: #========== 获取 赛风 版本信息 ==========#
:psiphonVersion
set "final_num="
set "download_url="
set "versionPage=%temp%\WinToolbox-Psiphon-%random%-%random%.html"
set "versionResult=%versionPage%.txt"
%proxyWget% --user-agent=%userAgent% --tries=3 --timeout=20 -O "%versionPage%" https://psiphon.ca/zh/download.html --no-check-certificate
if errorlevel 1 goto :VersionFailed
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\resolve_official_download.ps1" -Product Psiphon -HtmlPath "%versionPage%" >"%versionResult%"
if errorlevel 1 goto :VersionFailed
for /f "usebackq tokens=1* delims==" %%A in ("%versionResult%") do (
    if "%%A"=="final_num" set "final_num=%%B"
    if "%%A"=="download_url" set "download_url=%%B"
)
if not defined final_num goto :VersionFailed
if not defined download_url goto :VersionFailed
del /f /q "%versionPage%" "%versionResult%" >nul 2>nul
echo.
echo 检测到赛风官方 Windows 下载文件：%final_num%
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动开始下载" -DefaultChoice Y -Seconds 10
set "confirmExit=%errorlevel%"
if "%confirmExit%"=="1" (
    echo 已取消下载。
    pause
    exit /b 1
)
if not "%confirmExit%"=="0" (
    echo 下载确认工具运行失败，请检查 PowerShell 和 bin\confirm_with_countdown.ps1。
    pause
    exit /b 1
)
exit /b 0

:VersionFailed
echo 获取赛风官方下载信息失败，请检查网络和代理设置。
echo 诊断网页："%versionPage%"
echo 解析结果："%versionResult%"
pause
exit /b 1

:ParserSelfTest
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\resolve_official_download.ps1" -SelfTest
exit /b %errorlevel%

:: #===== psiphon ===== 获取版本信息结束 ==========#

:: #========== 检查是否存在同名文件 ==========#
:CheckFileName

set fileName=
if exist "%~1" (
	cls & echo.
	for /f "delims=" %%i in ("%~1") do set fileName=%%~nxi
	echo %thisMonth% 文件夹下已经存在 !fileName! & echo. 
	"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "继续下载会将其覆盖，是否继续下载，十秒后自动开始下载" -DefaultChoice Y -Seconds 10
	if !errorlevel!==1 goto begin2
	del /f /q "%~1" 2>nul
)

goto :eof
:: #========== 检查是否存在同名文件 ==========#




:: #========== 后期检查 ==========#
:CheckDownload

:: 检查文件下载是否完成
set fileName=
dir /b /a-d "%~dp0%thisMonth%\%~1" >nul 2>nul && (
	for /f "delims=" %%i in ('dir /b /a-d "%~dp0%thisMonth%\%~1"') do set fileName=%%~i
	for %%F in ("%~dp0%thisMonth%\!fileName!") do if %%~zF LEQ 0 exit /b 1
	call :SingleSoftSig "%~dp0%thisMonth%\!fileName!"
	if errorlevel 1 exit /b 1
) || (
	echo. & echo 未下载，请重新执行脚本下载！
	echo. & pause
	goto :Begin2
)

goto :eof

:: #========== 检查结束 ==========#



:: #========== 检查单个软件数字签名 ==========#
:SingleSoftSig

PowerShell -Command "& { $item = dir '%~1';Write-Host "`n正在检查 $($item.Name) 的数字签名...";$sig=Get-AuthenticodeSignature $item.FullName;if ( $sig.Status -eq 'Valid' ){Write-Host "`n此数字签名正常" -ForegroundColor Green;exit 0} else {Write-Host "`n此数字签名异常" -ForegroundColor Red;exit 1}}"

goto :eof
:: #=====  数字签名 ===== 检查结束 ==========#


:: #========== 原始文件删除 ==========#

:SignatureFailed
echo.
echo 数字签名验证失败，下载文件已保留在暂存目录供检查。
echo 请检查文件来源和网络代理后重新下载。
echo.
pause
exit /b 1

:DownloadFailed
echo.
echo %~n0 下载失败，网络可能中断下载。
echo 部分文件已保留在暂存目录，可重新运行以继续下载。
echo 建议检查网络和代理设置。
echo.
pause
exit /b 1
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

:: 检查 wget 是否存在
if not exist "%~dp0bin\proxy\wget.exe" (
	echo. & echo.缺少 bin\proxy 目录下的 wget.exe 软件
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


:: #========== 设置代理 ==========#
:SetProxy
for /F "tokens=1-3 delims==:" %%A in ('type "%~dp0bin\config.ini"') do (
	if "%%~A"=="http" (set "ip=%%~B" &set "port=%%~C")
)

:: 设置代理
cls
echo.
echo.正在设置代理...
set http_proxy=http://%ip%:%port%
set https_proxy=https://%ip%:%port%
echo.
echo %http_proxy%
echo %https_proxy%
echo.
echo 设置代理完成！
ping 127.1 -n 2 >nul

goto :eof
:: #===== 设置代理 ===== 结束 ==========#


