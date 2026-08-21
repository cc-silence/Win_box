:版本:01
@echo off & cd /d %~dp0

SetLocal EnableDelayedExpansion
title %~n0 & color 0a
%1 %2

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
set "downloadCurl=%~dp0bin\curl\curl.exe"
set "downloadProgress=%~dp0bin\curl\download_with_progress.ps1"


title %~n0

MODE con: COLS=60 lines=28
:: 初始化
set http_proxy=
set https_proxy=

call "%~dp0bin\direct_network_config.bat"
if errorlevel 1 (
    echo Direct-download network configuration is invalid. No download was started.
    pause
    exit /b 2
)
set "http_proxy=%DIRECT_PAGE_PROXY_URL%"

call :7z

exit

:: #========== 下载 7z ==========#
:7z
:: 设置代理
cls
call :ShowNetworkMode

:: 获取7z最新版本号
call :7zVersion

::检查系统版本
cls
if defined PROCESSOR_ARCHITEW6432 (goto :choice1) else if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" (goto :choice1) else if /i "%PROCESSOR_ARCHITECTURE%"=="ARM64" (goto :choice1) else (goto :choice2)

:choice1
echo.
echo 当前系统：64 位
echo 默认下载：64 位版本
echo 按 Y 下载 64 位版本；按 N 下载 32 位版本
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "10秒后自动开始下载64位" -DefaultChoice Y -Seconds 10
if %errorlevel%==0 (
set url7z=https://7-zip.org/a/7z%num%-x64.exe
goto :download)
if %errorlevel%==1 (
set url7z=https://7-zip.org/a/7z%num%.exe
goto :download
)

:choice2
echo.
echo 当前系统：32 位
echo 默认下载：32 位版本
echo 按 Y 下载 32 位版本；按 N 下载 64 位版本
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "10秒后自动开始下载32位" -DefaultChoice Y -Seconds 10
if %errorlevel%==0 (
set url7z=https://7-zip.org/a/7z%num%.exe
goto :download)
if %errorlevel%==1 (
set url7z=https://7-zip.org/a/7z%num%-x64.exe
goto :download
)

:: 调用 wget 开始下载
:download
if not exist "%~dp0%thisMonth%\" mkdir "%thisMonth%"
for %%I in ("%url7z%") do set "file7z=%%~nxI"
call :ShowNetworkMode
PowerShell.exe -NoProfile -ExecutionPolicy Bypass -File "%downloadProgress%" -CurlPath "%downloadCurl%" -Url "%url7z%" -OutputPath "%~dp0%thisMonth%\%file7z%" -ProxyUrl "%http_proxy%"
if errorlevel 1 (
    echo 7-Zip download failed.
    call :de
    pause
    exit /b 1
)

if not exist "%downloadDirResolved%" md "%downloadDirResolved%" >nul
xcopy "%~dp0%thisMonth%\7z*.exe" "%downloadDirResolved%\" /f /r /y >nul 2>nul

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "7z已下载完成,10秒后自动退出" -DefaultChoice Y -Seconds 10 -CountdownOnly

::删除多余文件
call :de
exit

goto :eof
:: #===== 7z ===== 下载结束 ==========#


:: 作用：在清屏后的实际下载前重复显示本次网络模式。
:: 返回：无；只输出当前模式，不修改配置或环境变量。
:ShowNetworkMode
if /i "%DIRECT_PAGE_NETWORK_MODE%"=="proxy" (
    echo 当前网络：代理（%DIRECT_PAGE_PROXY_URL:http://=%）
) else (
    echo 当前网络：直连
)
goto :eof

:: #========== 获取 7z 版本信息 ==========#
:7zVersion

:: 下载7z版本网页
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul
PowerShell.exe -NoProfile -ExecutionPolicy Bypass -File "%downloadProgress%" -CurlPath "%downloadCurl%" -Url "https://7-zip.org/" -OutputPath "%~dp0releases" -ProxyUrl "%http_proxy%"
if errorlevel 1 (
    echo 7-Zip version page download failed.
    goto :7zVersion
)

:: 检测是否已下载
dir /b /a-d releases >nul 2>nul && (echo 7z版本显示网页已下载！ & ping -n 1 127.0.0.1 >nul) || (echo 7z版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :7zVersion)

:: 获取7z最新版本号
for /F "tokens=3 delims=<>" %%A in ('type releases ^| findstr /i "<P><B>Download 7-Zip*"') do (
        echo %%A >>temp3.txt)

if not exist temp3.txt (echo 网页下载失败，将重新下载！& ping -n 3 127.0.0.1 >nul &goto :7zVersion)

for /F "tokens=3 delims= " %%i in (temp3.txt) do (
    set final_num=%%i)

set num=%final_num:.=%

if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul

echo.
echo.检测到要下载的 7z最新版本号为%final_num%
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动开始下载" -DefaultChoice Y -Seconds 10
if %errorlevel%==1 exit

goto :eof
:: #===== 7z ===== 获取版本信息结束 ==========#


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



