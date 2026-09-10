:: 更改下载地址，直连下载更改代理下载。

:版本:02
@echo off & cd /d %~dp0

SetLocal EnableDelayedExpansion
title %~n0 & color 0a
%1 %2

MODE con: COLS=60 lines=28

set date0=%date:~5,2%%date:~8,2%
set thisMonth=00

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

:: 读取配置并赋予变量
for /f "tokens=1* delims==" %%A in ('type "%~dp0bin\config.ini"') do set "%%A=%%~B"

:: 定义 wget 路径变量
set proxyWget="%~dp0bin\proxy\wget.exe"

:: 初始化
set http_proxy=
set https_proxy=

call :vmware

exit

:: #========== 下载 vmware ==========#
:vmware
:: 设置代理
call :SetProxy
cls

:: 获取vmware内核最新版本号
call :vmwareVersion


:: 调用 wget 开始下载
:download
if not exist "%~dp0%thisMonth%\" mkdir "%thisMonth%"
%proxyWget% -c -P"%~dp0%thisMonth%" --user-agent=%userAgent% --tries=10 --waitretry=5 --read-timeout=30 --timeout=30 "%urlvmware%" --no-check-certificate
if errorlevel 1 (
    echo VMware 下载失败，请检查网络或代理后重新执行脚本。
    echo 已保留临时文件，下次运行会继续断点续传。
    %itIsStop:"=%
    exit
)

call :CheckDownload "%filename%"
if errorlevel 1 (
    echo VMware 文件未下载完整或数字签名异常，已保留临时文件。
    %itIsStop:"=%
    exit
)

if not exist "%downloadDirResolved%" md "%downloadDirResolved%" >nul
xcopy "%~dp0%thisMonth%\%filename%" "%downloadDirResolved%\" /f /r /y >nul 2>nul

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "vmware已下载完成,10秒后自动退出" -DefaultChoice Y -Seconds 10 -CountdownOnly

:: 后期检查

rem 已在复制前完成检查

%itIsStop:"=%

::删除多余文件
call :de
REM exit
START "" "%downloadDirResolved%"
goto :eof
:: #===== vmware内核 ===== 下载结束 ==========#

:: #========== 获取 vmware 版本信息 ==========#
:vmwareVersion

:: 下载vmware版本信息
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q latest* >nul 2>nul
del /f /q temp* >nul 2>nul
%proxyWget% --header="User-Agent: wget" --header="Accept: application/vnd.github.v3+json" -O releases "https://api.github.com/repos/201853910/VMwareWorkstation/releases/latest" --no-check-certificate

:: 检测是否已下载
if exist "releases" (echo VMware版本信息已下载！ & ping -n 1 127.0.0.1 >nul) else (echo VMware版本信息下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :vmwareVersion)

:: 获取vmware最新版本下载地址
PowerShell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand JABqAHMAbwBuACAAPQAgAEcAZQB0AC0AQwBvAG4AdABlAG4AdAAgAC0AUgBhAHcAIAAtAEwAaQB0AGUAcgBhAGwAUABhAHQAaAAgACcALgBcAHIAZQBsAGUAYQBzAGUAcwAnACAAfAAgAEMAbwBuAHYAZQByAHQARgByAG8AbQAtAEoAcwBvAG4ACgBmAHUAbgBjAHQAaQBvAG4AIABHAGUAdAAtAFYAbQB3AGEAcgBlAFYAZQByAHMAaQBvAG4ASwBlAHkAKABbAHMAdAByAGkAbgBnAF0AJABuAGEAbQBlACkAIAB7AAoAIAAgACAAIAAkAGgAYQBsAGYAIAA9ACAAWwByAGUAZwBlAHgAXQA6ADoATQBhAHQAYwBoACgAJABuAGEAbQBlACwAIAAnAEYAdQBsAGwALQAoAFwAZAArACkAWwBoAEgAXQAoAFwAZAArACkAKAA/ADoAWwB1AFUAXQAoAFwAZAArACkAKQA/ACgAPwA6AFsALQBfAF0AKABcAGQAKwApACkAPwAnACwAIAAnAEkAZwBuAG8AcgBlAEMAYQBzAGUAJwApAAoAIAAgACAAIABpAGYAIAAoACQAaABhAGwAZgAuAFMAdQBjAGMAZQBzAHMAKQAgAHsACgAgACAAIAAgACAAIAAgACAAJAB1AHAAZABhAHQAZQAgAD0AIAAwAAoAIAAgACAAIAAgACAAIAAgAGkAZgAgACgAJABoAGEAbABmAC4ARwByAG8AdQBwAHMAWwAzAF0ALgBTAHUAYwBjAGUAcwBzACkAIAB7ACAAJAB1AHAAZABhAHQAZQAgAD0AIABbAGkAbgB0AF0AJABoAGEAbABmAC4ARwByAG8AdQBwAHMAWwAzAF0ALgBWAGEAbAB1AGUAIAB9AAoAIAAgACAAIAAgACAAIAAgACQAYgB1AGkAbABkACAAPQAgADAACgAgACAAIAAgACAAIAAgACAAaQBmACAAKAAkAGgAYQBsAGYALgBHAHIAbwB1AHAAcwBbADQAXQAuAFMAdQBjAGMAZQBzAHMAKQAgAHsAIAAkAGIAdQBpAGwAZAAgAD0AIABbAGkAbgB0AF0AJABoAGEAbABmAC4ARwByAG8AdQBwAHMAWwA0AF0ALgBWAGEAbAB1AGUAIAB9AAoAIAAgACAAIAAgACAAIAAgAHIAZQB0AHUAcgBuACAAKAAnADEALQB7ADAAOgBEADYAfQAtAHsAMQA6AEQANgB9AC0AewAyADoARAA2AH0ALQB7ADMAOgBEADEAMgB9ACcAIAAtAGYAIABbAGkAbgB0AF0AJABoAGEAbABmAC4ARwByAG8AdQBwAHMAWwAxAF0ALgBWAGEAbAB1AGUALAAgAFsAaQBuAHQAXQAkAGgAYQBsAGYALgBHAHIAbwB1AHAAcwBbADIAXQAuAFYAYQBsAHUAZQAsACAAJAB1AHAAZABhAHQAZQAsACAAJABiAHUAaQBsAGQAKQAKACAAIAAgACAAfQAKACAAIAAgACAAJABkAG8AdAB0AGUAZAAgAD0AIABbAHIAZQBnAGUAeABdADoAOgBNAGEAdABjAGgAKAAkAG4AYQBtAGUALAAgACcARgB1AGwAbAAtACgAWwAwAC0AOQBdACsAKAA/ADoAXAAuAFsAMAAtADkAXQArACkAKwApACgAPwA6AFsALQBfAF0AKABbADAALQA5AF0AKwApACkAPwAnACwAIAAnAEkAZwBuAG8AcgBlAEMAYQBzAGUAJwApAAoAIAAgACAAIABpAGYAIAAoACQAZABvAHQAdABlAGQALgBTAHUAYwBjAGUAcwBzACkAIAB7AAoAIAAgACAAIAAgACAAIAAgACQAcABhAHIAdABzACAAPQAgAEAAKAAkAGQAbwB0AHQAZQBkAC4ARwByAG8AdQBwAHMAWwAxAF0ALgBWAGEAbAB1AGUAIAAtAHMAcABsAGkAdAAgACcAXAAuACcAIAB8ACAARgBvAHIARQBhAGMAaAAtAE8AYgBqAGUAYwB0ACAAewAgACcAewAwADoARAA2AH0AJwAgAC0AZgAgAFsAaQBuAHQAXQAkAF8AIAB9ACkACgAgACAAIAAgACAAIAAgACAAdwBoAGkAbABlACAAKAAkAHAAYQByAHQAcwAuAEMAbwB1AG4AdAAgAC0AbAB0ACAANAApACAAewAgACQAcABhAHIAdABzACAAKwA9ACAAJwAwADAAMAAwADAAMAAnACAAfQAKACAAIAAgACAAIAAgACAAIAAkAGIAdQBpAGwAZAAgAD0AIAAwAAoAIAAgACAAIAAgACAAIAAgAGkAZgAgACgAJABkAG8AdAB0AGUAZAAuAEcAcgBvAHUAcABzAFsAMgBdAC4AUwB1AGMAYwBlAHMAcwApACAAewAgACQAYgB1AGkAbABkACAAPQAgAFsAaQBuAHQAXQAkAGQAbwB0AHQAZQBkAC4ARwByAG8AdQBwAHMAWwAyAF0ALgBWAGEAbAB1AGUAIAB9AAoAIAAgACAAIAAgACAAIAAgAHIAZQB0AHUAcgBuACAAKAAnADAALQB7ADAAfQAtAHsAMQA6AEQAMQAyAH0AJwAgAC0AZgAgACgAJABwAGEAcgB0AHMAIAAtAGoAbwBpAG4AIAAnAC0AJwApACwAIAAkAGIAdQBpAGwAZAApAAoAIAAgACAAIAB9AAoAIAAgACAAIAByAGUAdAB1AHIAbgAgACcAMAAnAAoAfQAKACQAYQBzAHMAZQB0ACAAPQAgACQAagBzAG8AbgAuAGEAcwBzAGUAdABzACAAfAAgAFcAaABlAHIAZQAtAE8AYgBqAGUAYwB0ACAAewAgACQAXwAuAG4AYQBtAGUAIAAtAG0AYQB0AGMAaAAgACcAXgBWAE0AdwBhAHIAZQAtAFcAbwByAGsAcwB0AGEAdABpAG8AbgAtAEYAdQBsAGwALQAuACoAXAAuAGUAeABlACQAJwAgAH0AIAB8ACAAUwBvAHIAdAAtAE8AYgBqAGUAYwB0ACAAewAgAEcAZQB0AC0AVgBtAHcAYQByAGUAVgBlAHIAcwBpAG8AbgBLAGUAeQAgACQAXwAuAG4AYQBtAGUAIAB9ACAAfAAgAFMAZQBsAGUAYwB0AC0ATwBiAGoAZQBjAHQAIAAtAEwAYQBzAHQAIAAxAAoAaQBmACAAKAAkAGEAcwBzAGUAdAApACAAewAKACAAIAAgACAAJAB2AGUAcgBzAGkAbwBuACAAPQAgACQAYQBzAHMAZQB0AC4AbgBhAG0AZQAgAC0AcgBlAHAAbABhAGMAZQAgACcAXgBWAE0AdwBhAHIAZQAtAFcAbwByAGsAcwB0AGEAdABpAG8AbgAtAEYAdQBsAGwALQAnACwAIAAnACcAIAAtAHIAZQBwAGwAYQBjAGUAIAAnAFwALgBlAHgAZQAkACcALAAgACcAJwAKACAAIAAgACAAQAAoAAoAIAAgACAAIAAgACAAIAAgACIAdQByAGwAdgBtAHcAYQByAGUAPQAkACgAJABhAHMAcwBlAHQALgBiAHIAbwB3AHMAZQByAF8AZABvAHcAbgBsAG8AYQBkAF8AdQByAGwAKQAiAAoAIAAgACAAIAAgACAAIAAgACIAZgBpAGwAZQBuAGEAbQBlAD0AJAAoACQAYQBzAHMAZQB0AC4AbgBhAG0AZQApACIACgAgACAAIAAgACAAIAAgACAAIgB2AGEAcgA9ACQAKAAkAGoAcwBvAG4ALgB0AGEAZwBfAG4AYQBtAGUAKQAiAAoAIAAgACAAIAAgACAAIAAgACIAZgBpAG4AYQBsAF8AbgB1AG0APQAkAHYAZQByAHMAaQBvAG4AIgAKACAAIAAgACAAKQAgAHwAIABTAGUAdAAtAEMAbwBuAHQAZQBuAHQAIAAtAEUAbgBjAG8AZABpAG4AZwAgAGEAcwBjAGkAaQAgAC0ATABpAHQAZQByAGEAbABQAGEAdABoACAAJwAuAFwAdABlAG0AcAA0AC4AdAB4AHQAJwAKAH0ACgA=

set urlvmware=
set filename=
set var=
set final_num=
if exist "temp4.txt" (
    for /f "tokens=1* delims==" %%A in ('type temp4.txt') do set "%%A=%%B"
)

if not defined urlvmware (echo VMware版本信息解析失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :vmwareVersion)
if not defined filename (echo VMware版本信息解析失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :vmwareVersion)

if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul

echo.
echo VMware 最新版本文件为%filename%
echo.
echo.检测到要下载的 VMware 软件是%final_num%版本的
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动开始下载" -DefaultChoice Y -Seconds 10
if %errorlevel%==1 exit

MODE con: COLS=85 lines=36
cls

echo. & echo. 开始下载 VMware 软件 & echo.
ping 127.1 -n 2 >nul

goto :eof
:: #====VMware======下载结束==========#
:: #========== 后期检查 ==========#
:CheckDownload

:: 检查文件下载是否完成
set fileName=
dir /b /a-d "%~dp0%thisMonth%\%~1" >nul 2>nul && (
	for /f "delims=" %%i in ('dir /b /a-d "%~dp0%thisMonth%\%~1"') do set fileName=%%~i
	call :SingleSoftSig "%~dp0%thisMonth%\!fileName!"
	if !errorlevel!==1 exit /b 1
) || (
	echo. & echo 未下载，请重新执行脚本下载！
	exit /b 1
)

exit /b 0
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




:: #========== 端口放行 ==========#
:80port

::开放IP策略80端口
netsh ipsec static add filter filterlist=放行80端口 me any protocol=TCP dstport=80 >nul
netsh ipsec static add rule name=放行80端口 Policy=B机半隔离安全策略 filterlist=放行80端口 filteraction=允许 activate=yes >nul

goto :eof

:: #========== 放行结束 ==========#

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
set https_proxy=http://%ip%:%port%
echo.
echo %http_proxy%
echo %https_proxy%
echo.
echo 设置代理完成！
ping 127.1 -n 2 >nul

goto :eof
:: #===== 设置代理 ===== 结束 ==========#

:eof
