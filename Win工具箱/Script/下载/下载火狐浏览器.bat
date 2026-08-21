:版本:01
@echo off & cd /d %~dp0

SetLocal EnableDelayedExpansion
title %~n0 & color 0a
%1 %2

set date0=%date:~5,2%%date:~8,2%
set thisMonth=00

:begin2
MODE con: COLS=60 lines=28

:: 初始化检查
call :SelfCheck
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

:: 初始化
set http_proxy=
set https_proxy=

set directWget=
:: 读取配置并赋予变量
for /f "tokens=1* delims==" %%M in ('type "%~dp0bin\config.ini"') do set "%%M=%%~N"

call :SetProxy
set directWget="%~dp0bin\proxy\wget.exe"


set itIsStop="echo. & echo.请按任意键返回... & pause >nul"

::检查系统版本
cls
if defined PROCESSOR_ARCHITEW6432 (goto :choice1) else if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" (goto :choice1) else if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" (goto :choice1) else (goto :choice2)

:choice1
echo.
echo 当前系统：64 位
echo 默认下载：64 位版本
echo 按 Y 下载 64 位版本；按 N 下载 32 位版本
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "10秒后自动开始下载64位" -DefaultChoice Y -Seconds 10
if %errorlevel%==0 (call :DownFirefoxBrowser 64)
if %errorlevel%==1 (call :DownFirefoxBrowser 32)

:choice2
echo.
echo 当前系统：32 位
echo 默认下载：32 位版本
echo 按 Y 下载 32 位版本；按 N 下载 64 位版本
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "10秒后自动开始下载32位" -DefaultChoice Y -Seconds 10
if %errorlevel%==0 (call :DownFirefoxBrowser 32)
if %errorlevel%==1 (call :DownFirefoxBrowser 64)

exit

:: #========== 下载火狐浏览器 ==========#
:DownFirefoxBrowser

cls

:: 获取火狐版本号
cls
echo. & echo.获取 Firefox Browser 最新版本号...
echo.
call :GetFirefoxVer "%~1"
ping 127.1 -n 3 >nul

:: 检查是否有同名文件存在
call :CheckFileName "%~dp0%thisMonth%\Firefox Setup %firefoxVer%_x%~1.exe"

cls

echo. & echo. 开始下载 火狐浏览器 x%~1 位 & echo.
ping 127.1 -n 1 >nul

:: 调用 wget 开始下载
if not exist "%~dp0%thisMonth%\" mkdir "%thisMonth%"
%directWget% -c -P "%~dp0%thisMonth%" --user-agent=%userAgent% --tries=10 !urlFirefox%~1! --no-check-certificate
cd %~dp000
ren "index.html@product=firefox-esr-latest-ssl&os=win&lang=zh-TW" "Firefox Setup %firefoxVer%.exe" >nul 2>nul
ren "index.html@product=firefox-esr-latest-ssl&os=win64&lang=zh-TW" "Firefox Setup %firefoxVer%.exe" >nul>nul

if not exist "%downloadDirResolved%" md "%downloadDirResolved%" >nul
xcopy "%~dp0%thisMonth%\Firefox*esr.exe" "%downloadDirResolved%\" /f /r /y >nul 2>nul

:: 检查数字签名
call :CheckDownload "Firefox*esr.exe"

%itIsStop:"=%

::删除多余文件
call :de

exit
:: #==== 火狐 ======下载结束==========#


:: #========== 获取 火狐 版本信息 ==========#
:GetFirefoxVer

:: 解析火狐下载地址
cd.>"%temp%\%rand%.txt"
%directWget%  --user-agent=%userAgent% --tries=10 --spider !urlFirefox%~1! --no-check-certificate -a "%temp%\%rand%.txt"
if %errorlevel%==0 echo. & echo.已获取火狐信息
if not %errorlevel%==0 (
	del /f /q "%temp%\%rand%.txt" 2>nul
	echo. & echo.获取失败，请检查网络链接以及是否启动代理软件...
	echo. & pause & goto :GetFirefoxVer
)
set firefoxVer=
for /f "tokens=1-9 delims=/" %%A in ('
	findstr /i "^Location:.*esr/*" "%temp%\%rand%.txt" 2^>nul
') do set firefoxVer=%%F
del /f /q "%temp%\%rand%.txt" 2>nul

::检测所安装的火狐版本号
set pth=C:\software\Mozilla firefox\Mozilla Firefox
set ver=0
if exist "%pth%\platform.ini" (
for /F "tokens=2 delims== " %%a in ('type "%pth%\platform.ini" ^| findstr /i "Milestone"') do (
    set ver=%%a
	)
)

if "%firefoxVer%" equ "%ver%esr" (goto :1) else (goto :2)

:1
echo.
echo.检测到要下载的火狐浏览器最新版本号为%firefoxVer%，与系统中所安装的版本相同
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动取消下载" -DefaultChoice N -Seconds 10
if %errorlevel%==1 exit

goto :eof

:2
echo.
echo.检测到要下载的火狐浏览器最新版本号为%firefoxVer%
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动开始下载" -DefaultChoice Y -Seconds 10
if %errorlevel%==1 exit

goto :eof
:: #===== 火狐 ===== 获取版本信息结束 ==========#


:: #========== 检查是否存在同名文件 ==========#
:CheckFileName

set fileName=
if exist "%~1" (
	cls & echo.
	for /f "delims=" %%i in ("%~1") do set fileName=%%~nxi
	echo %thisMonth% 文件夹下已经存在 !fileName! & echo. 
	"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "继续下载会将其覆盖，是否继续下载，十秒后自动开始下载" -DefaultChoice Y -Seconds 10
	if !errorlevel!==1 exit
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

