:版本:01
@echo off & cd /d %~dp0

SetLocal EnableDelayedExpansion
title %~n0 & color 0a
%1 %2

set date0=%date:~5,2%%date:~8,2%
set thisMonth=00

:: 初始化检查
call :SelfCheck

:: 读取配置并赋予变量
for /f "tokens=1* delims==" %%A in ('type "%~dp0bin\config.ini"') do set "%%A=%%~B"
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
cd /d "%~dp0"

:: 定义 wget 路径变量
set proxyWget="%~dp0bin\proxy\wget.exe"


title %~n0

MODE con: COLS=60 lines=28
:: 初始化
set http_proxy=
set https_proxy=

call :hysteria

exit

:: #========== 下载 hysteria ==========#
:hysteria
:: 设置代理
call :SetProxy
cls

:: 获取hysteria最新版本号
call :hysteriaVersion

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
set urlhy=https://github.com/apernet/hysteria/releases/download/%final_num%/hysteria-windows-amd64.exe
goto :download)
if %errorlevel%==1 (
set urlhy=https://github.com/apernet/hysteria/releases/download/%final_num%/hysteria-windows-386.exe
goto :download
)

:choice2
echo.
echo 当前系统：32 位
echo 默认下载：32 位版本
echo 按 Y 下载 32 位版本；按 N 下载 64 位版本
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "10秒后自动开始下载32位" -DefaultChoice Y -Seconds 10
if %errorlevel%==0 (
set urlhy=https://github.com/apernet/hysteria/releases/download/%final_num%/hysteria-windows-386.exe
goto :download)
if %errorlevel%==1 (
set urlhy=https://github.com/apernet/hysteria/releases/download/%final_num%/hysteria-windows-amd64.exe
goto :download
)

:: 调用 wget 开始下载
:download
if not exist "%~dp0%thisMonth%\" mkdir "%~dp0%thisMonth%"
%proxyWget% -c -P"%~dp0%thisMonth%" --user-agent=%userAgent% --tries=10 %urlhy% --no-check-certificate
if errorlevel 1 goto :DownloadFailed
for %%F in ("%urlhy%") do set "artifactName=%%~nxF"
set "stageFile=%~dp0%thisMonth%\%artifactName%"
if not exist "%stageFile%" goto :DownloadFailed
for %%F in ("%stageFile%") do if %%~zF LEQ 0 goto :DownloadFailed

if not exist "%downloadDirResolved%" md "%downloadDirResolved%" >nul
xcopy "%stageFile%" "%downloadDirResolved%\" /f /r /y >nul 2>nul
if errorlevel 1 goto :DownloadFailed
set "finalFile=%downloadDirResolved%\%artifactName%"
if not exist "%finalFile%" goto :DownloadFailed
for %%F in ("%finalFile%") do if %%~zF LEQ 0 goto :DownloadFailed

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "hysteria已下载完成,10秒后自动退出" -DefaultChoice Y -Seconds 10 -CountdownOnly

::删除多余文件
call :de
exit

goto :eof
:: #===== hysteria ===== 下载结束 ==========#



:: #========== 获取 hysteria 版本信息 ==========#
:hysteriaVersion

:: 下载hysteria版本网页
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul
del /f /q latest* >nul 2>nul
%proxyWget% --user-agent=%userAgent% --tries=10 https://github.com/apernet/hysteria/releases/latest --no-check-certificate

:: 检测是否已下载
timeout /t 1 >nul
ren latest releases >nul 2>nul
timeout /t 1 >nul
dir /b /a-d releases >nul 2>nul && (echo hysteria版本显示网页已下载！ & ping -n 1 127.0.0.1 >nul) || (echo hysteria版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :hysteriaVersion)

:: 获取hysteria最新版本号
PowerShell.exe -NoProfile -ExecutionPolicy Bypass -Command "$content = [System.IO.File]::ReadAllText('%~dp0releases'); $m = [regex]::Match($content, 'releases/tag/(app/v[0-9][0-9A-Za-z._-]*)'); if ($m.Success) { [System.IO.File]::WriteAllText('%~dp0temp3.txt', $m.Groups[1].Value.Trim([char]34), [System.Text.Encoding]::ASCII) }"

for /F "usebackq delims=" %%m in ("%~dp0temp3.txt") do (
    set var=%%m
)

if not defined var (echo hysteria版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :hysteriaVersion)

set final_num=%var:"=%

if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul

::查看所安装的hysteria版本
set pth=C:\software\simproxy\proxy\hysteria2
set ver=0
if exist "%pth%\hysteria.exe" (
for /F "usebackq delims=" %%a in (`PowerShell.exe -NoProfile -ExecutionPolicy Bypass -Command "$m=[regex]::Match((& '%pth%\hysteria.exe' version 2>$null | Select-Object -Last 30) -join [char]10, '(?m)^Version:\s*([^\s]+)'); if ($m.Success) { Write-Output $m.Groups[1].Value } "`) do (
    set ver=%%a
	)
)

if "%final_num%" equ "app/%ver%" (goto :1) else (goto :2)

:1
echo.
echo.检测到要下载的 hysteria 内核最新版本号为%final_num%，与系统中所安装的版本相同
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动取消下载" -DefaultChoice N -Seconds 10
if %errorlevel%==1 exit

goto :eof

:2
echo.
echo.检测到要下载的 hysteria 内核最新版本号为%final_num%
echo.
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "是否继续下载，10秒后自动开始下载" -DefaultChoice Y -Seconds 10
if %errorlevel%==1 exit

goto :eof
:: #===== hysteria ===== 获取版本信息结束 ==========#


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
set https_proxy=http://%ip%:%port%
echo.
echo %http_proxy%
echo %https_proxy%
echo.
echo 设置代理完成！
ping 127.1 -n 2 >nul

goto :eof
:: #===== 设置代理 ===== 结束 ==========#




