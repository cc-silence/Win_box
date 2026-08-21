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
set proxyWget="%~dp0bin\proxy\wget.exe"


title %~n0

MODE con: COLS=60 lines=28
:: 初始化
set http_proxy=
set https_proxy=

call :sing-box

exit

:: #========== 下载 sing-box内核 ==========#
:sing-box
:: 设置代理
call :SetProxy
cls

:: 获取sing-box内核最新版本号
call :sing-boxVersion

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
set urlsing-box=https://github.com/SagerNet/sing-box/releases/download/v%final_num%/sing-box-%final_num%-windows-amd64.zip
goto :download)
if %errorlevel%==1 (
set urlsing-box=https://github.com/SagerNet/sing-box/releases/download/v%final_num%/sing-box-%final_num%-windows-386.zip
goto :download
)

:choice2
echo.
echo 当前系统：32 位
echo 默认下载：32 位版本
echo 按 Y 下载 32 位版本；按 N 下载 64 位版本
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "10秒后自动开始下载32位" -DefaultChoice Y -Seconds 10
if %errorlevel%==0 (
set urlsing-box=https://github.com/SagerNet/sing-box/releases/download/v%final_num%/sing-box-%final_num%-windows-386.zip
goto :download
)
if %errorlevel%==1 (
set urlsing-box=https://github.com/SagerNet/sing-box/releases/download/v%final_num%/sing-box-%final_num%-windows-amd64.zip
goto :download
)

:: 调用 wget 开始下载
:download
if not exist "%~dp0%thisMonth%\" mkdir "%thisMonth%"
%proxyWget% -c -P"%~dp0%thisMonth%" --user-agent=%userAgent% --tries=10 %urlsing-box% --no-check-certificate
if errorlevel 1 goto :DownloadFailed
for %%F in ("%urlsing-box%") do set "artifactName=%%~nxF"
set "stageFile=%~dp0%thisMonth%\%artifactName%"
if not exist "%stageFile%" goto :DownloadFailed
for %%F in ("%stageFile%") do if %%~zF LEQ 0 goto :DownloadFailed

if not exist "%downloadDirResolved%" md "%downloadDirResolved%" >nul
xcopy "%stageFile%" "%downloadDirResolved%\" /f /r /y >nul 2>nul
if errorlevel 1 goto :DownloadFailed
set "finalFile=%downloadDirResolved%\%artifactName%"
if not exist "%finalFile%" goto :DownloadFailed
for %%F in ("%finalFile%") do if %%~zF LEQ 0 goto :DownloadFailed

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "sing-box内核已下载完成,10秒后自动退出" -DefaultChoice Y -Seconds 10 -CountdownOnly

::删除多余文件
call :de
exit

goto :eof
:: #===== sing-box内核 ===== 下载结束 ==========#



:: #========== 获取 sing-box内核 版本信息 ==========#
:sing-boxVersion

:: 下载sing-box版本网页
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul
del /f /q latest* >nul 2>nul
%proxyWget% --user-agent=%userAgent% --tries=10 https://github.com/SagerNet/sing-box/releases/latest --no-check-certificate

:: 检测是否已下载
timeout /t 1 >nul
ren latest releases >nul 2>nul
timeout /t 1 >nul
dir /b /a-d releases >nul 2>nul && (echo sing-box内核版本显示网页已下载！ & ping -n 1 127.0.0.1 >nul) || (echo sing-box内核版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :sing-boxVersion)
:: 获取sing-box内核最新版本号
PowerShell.exe -ExecutionPolicy Bypass -Command "$content = Get-Content -Path '%~dp0releases'; $regex = 'github.com/SagerNet/sing-box/releases/tag/\S+'; $matches = $content | Select-String -Pattern $regex -AllMatches; $matches.Matches.Value | Out-File -FilePath '%~dp0temp3.txt'"

for /F "tokens=6 delims=/" %%i in ('type temp3.txt') do (
    echo %%i >temp4.txt
    goto next1
)

:next1
for /F "tokens=1 delims= " %%m in ('type temp4.txt') do (
    set var=%%m
)

:next1
if not defined var (echo sing-box内核版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :sing-boxVersion)

set var=%var:v=%
set final_num=%var:"=%

if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul

::查看所安装的sing-box版本
set pth=C:\software\simproxy\proxy\singbox
set ver=0
if exist "%pth%\singbox.exe" (
for /F "tokens=2 delims= " %%a in ('%pth%\singbox.exe version ^| findstr /i "sing-box"') do (
    set ver=%%a
	)
)

if "%final_num%" equ "%ver%" (goto :1) else (goto :2)

:1
echo.
echo.检测到要下载的 sing-box 内核最新版本号为v%final_num%，与系统中所安装的版本相同
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动取消下载" -DefaultChoice N -Seconds 10
if %errorlevel%==1 exit

goto :eof

:2
echo.
echo.检测到要下载的 sing-box 内核最新版本号为v%final_num%
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动开始下载" -DefaultChoice Y -Seconds 10
if %errorlevel%==1 exit

goto :eof
:: #===== sing-box内核 ===== 获取版本信息结束 ==========#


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




