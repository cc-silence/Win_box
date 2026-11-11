:版本:01
@echo off & cd /d "%~dp0"

SetLocal EnableDelayedExpansion
if /i "%~1"=="--self-test" goto :TorSelfTest
title %~n0 & color 0a
%1 %2

set date0=%date:~5,2%%date:~8,2%
set thisMonth=00

:: 初始化检查
call :SelfCheck
if errorlevel 1 exit /b 1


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

MODE con: COLS=72 lines=28
:: 初始化
set http_proxy=
set https_proxy=

:: 设置代理
call :SetProxy
cls

:: 获取tor内核最新版本号
echo.
call :GetTorneiheVersion
set "torVersionResult=%errorlevel%"
if not "%torVersionResult%"=="0" exit /b %torVersionResult%

::检查系统版本
cls
if defined PROCESSOR_ARCHITEW6432 (goto :choice1) else if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" (goto :choice1) else if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" (goto :choice1) else (goto :choice2)

:choice1
echo.
echo 当前系统：64 位
echo 默认下载：64 位版本
echo 按 Y 下载 64 位版本；按 N 下载 32 位版本
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "10秒后自动开始下载64位" -DefaultChoice Y -Seconds 10
if errorlevel 2 goto :TorPromptFailed
if %errorlevel%==0 (
set "urlTor=%urlTor64%"
goto :download)
if %errorlevel%==1 (
set "urlTor=%urlTor32%"
goto :download

)

:choice2
echo.
echo 当前系统：32 位
echo 默认下载：32 位版本
echo 按 Y 下载 32 位版本；按 N 下载 64 位版本
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "10秒后自动开始下载32位" -DefaultChoice Y -Seconds 10
if errorlevel 2 goto :TorPromptFailed
if %errorlevel%==0 (
set "urlTor=%urlTor32%"
goto :download)
if %errorlevel%==1 (
set "urlTor=%urlTor64%"
goto :download
)

:: 调用 wget 开始下载
:download
if not defined urlTor (
    echo 官网未提供所选架构的最新正式版，请重新运行并选择另一架构。
    pause
    exit /b 1
)
if not exist "%~dp0%thisMonth%\" mkdir "%thisMonth%"
%proxyWget% -c -P"%~dp0%thisMonth%" --user-agent=%userAgent% --tries=10 %urlTor% --no-check-certificate
if errorlevel 1 goto :DownloadFailed
for %%F in ("%urlTor%") do set "artifactName=%%~nxF"
set "stageFile=%~dp0%thisMonth%\%artifactName%"
if not exist "%stageFile%" goto :DownloadFailed
for %%F in ("%stageFile%") do if %%~zF LEQ 0 goto :DownloadFailed

if not exist "%downloadDirResolved%" md "%downloadDirResolved%" >nul
xcopy "%stageFile%" "%downloadDirResolved%\" /f /r /y >nul 2>nul
if errorlevel 1 goto :DownloadFailed
set "finalFile=%downloadDirResolved%\%artifactName%"
if not exist "%finalFile%" goto :DownloadFailed
for %%F in ("%finalFile%") do if %%~zF LEQ 0 goto :DownloadFailed

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "tor内核已下载完成,10秒后自动返回" -DefaultChoice Y -Seconds 10 -CountdownOnly

::删除多余文件
call :de
exit

:: #===== tor内核 ===== 下载结束 ==========#

:: #========== 原始文件删除 ==========#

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
for %%F in ("%~dp0bin\curl\curl.exe" "%~dp0bin\resolve_tor_bundle.ps1" "%~dp0bin\confirm_with_countdown.ps1" "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe") do if not exist "%%~F" (
    echo 缺少下载依赖：%%~F
    pause
    exit /b 1
)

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





:: #========== 获取 Tor内核 版本信息 ==========#
:GetTorneiheVersion

set "torPage=%TEMP%\tor-core-%RANDOM%-%RANDOM%.html"
set "torLinks=%torPage%.txt"
set "urlTor64="
set "urlTor32="
set "final_num="
set "num="
set "torConnectionLog=%torPage%.connection.log"
"%~dp0bin\curl\curl.exe" -k --fail --location --silent --show-error --connect-timeout 10 --max-time 30 --retry 1 --output "%torPage%" "https://download.torproject.org/tor/" 2>"%torConnectionLog%"
set "torCurlExit=%errorlevel%"
if not "%torCurlExit%"=="0" goto :TorConnectionFailed
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\resolve_tor_bundle.ps1" -HtmlPath "%torPage%" > "%torLinks%"
if errorlevel 1 goto :TorVersionFailed
for /f "usebackq tokens=1* delims==" %%A in ("%torLinks%") do (
    if "%%A"=="final_num" set "final_num=%%B"
    if "%%A"=="num" set "num=%%B"
    if "%%A"=="urlTor64" set "urlTor64=%%B"
    if "%%A"=="urlTor32" set "urlTor32=%%B"
)
if not defined final_num goto :TorVersionFailed
if not defined num goto :TorVersionFailed
if not defined urlTor64 if not defined urlTor32 goto :TorVersionFailed
del /f /q "%torPage%" "%torLinks%" "%torConnectionLog%" >nul 2>nul

::查看所安装的tor内核版本
set pth=C:\software\simproxy\proxy\tor\tor
set ver=0
if exist "%pth%\tor.exe" (
for /F "tokens=3 delims= " %%a in ('%pth%\tor.exe --version ^| findstr /i "tor version"') do (
    set ver=%%a
    goto :next3
	)
)

:next3
if "%num%"=="%ver%" (goto :1) else (goto :2)

:1
echo.
echo.检测到要下载的 Tor 内核最新版本号为 %final_num% (tor %num%)，与系统中所安装的版本相同
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动取消下载" -DefaultChoice N -Seconds 10
if errorlevel 2 goto :TorPromptFailed
if %errorlevel%==1 (
    echo 已取消下载。
    pause
    exit /b 2
)

goto :eof

:2
echo.
echo.检测到要下载的 Tor 内核最新版本号为 %final_num% (tor %num%)
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动开始下载" -DefaultChoice Y -Seconds 10
if errorlevel 2 goto :TorPromptFailed
if %errorlevel%==1 (
    echo 已取消下载。
    pause
    exit /b 2
)

goto :eof
:: #===== Tor内核 ===== 获取版本信息结束 ==========#

:TorConnectionFailed
echo 连接 Tor 官网失败，连接工具错误码：%torCurlExit%
if "%torCurlExit%"=="35" echo 安全连接建立失败，请检查代理是否可用，或更换代理节点后重试。
if exist "%torConnectionLog%" type "%torConnectionLog%"
echo 连接诊断日志："%torConnectionLog%"
pause
exit /b 1

:TorVersionFailed
echo Tor 官网已连接，但版本解析失败，请检查诊断网页是否为正常下载页。
echo 诊断文件：%torPage%
echo 解析结果：%torLinks%
pause
exit /b 1

:TorPromptFailed
echo 确认工具执行失败，请检查 PowerShell 和 bin\confirm_with_countdown.ps1。
pause
exit /b 1

:TorSelfTest
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\resolve_tor_bundle.ps1" -SelfTest
exit /b %errorlevel%
