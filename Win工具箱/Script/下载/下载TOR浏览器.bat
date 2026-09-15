:版本:02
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

set itIsStop="echo. & echo.请按任意键返回... & pause >nul"

title %~n0

:begin2
MODE con: COLS=60 lines=28
:: 初始化
set http_proxy=
set https_proxy=

::检查系统版本
cls
if %PROCESSOR_ARCHITECTURE% == AMD64 (goto :choice1) else (goto :choice2)

:choice1
echo.
echo 检测到系统为64位，默认下载64位软件，如需下载32位软件，请输入N
choice /t 10 /c YN /d Y /m 10秒后自动开始下载64位
if %errorlevel%==1 (call :DownTorBrowser 64 & exit /b !errorlevel!)
if %errorlevel%==2 (call :DownTorBrowser 32 & exit /b !errorlevel!)

:choice2
echo.
echo 检测到系统为32位，默认下载32位软件，如需下载64位软件，请输入N
choice /t 10 /c YN /d Y /m 10秒后自动开始下载32位
if %errorlevel%==1 (call :DownTorBrowser 32 & exit /b !errorlevel!)
if %errorlevel%==2 (call :DownTorBrowser 64 & exit /b !errorlevel!)

exit

:: #========== 下载 洋葱浏览器 ==========#
:DownTorBrowser

:: 设置代理
call :SetProxy
cls

:: 获取洋葱最新版本号
call :GetTorVersion %~1
set "torVersionResult=!errorlevel!"
if "!torVersionResult!"=="2" exit /b 0
if not "!torVersionResult!"=="0" goto :TorVersionLookupFailed

ping 127.1 -n 2 >nul
cls
echo.

if "%~1"=="32" (
	cls
	rem 已存在文件时使用 wget -c 继续续传，不提前删除
	echo. & echo. 开始下载 洋葱浏览器 x32 位...版本：%final_num% & echo.
	ping 127.1 -n 2 >nul
) 
if "%~1"=="64" (
	cls
	rem 已存在文件时使用 wget -c 继续续传，不提前删除
	echo. & echo. 开始下载 洋葱浏览器 x64 位...版本：%final_num% & echo.
	ping 127.1 -n 2 >nul
)

:: 获取官方文件大小，完成判定只按实际字节数进行。
set "torExpectedSize="
set "torMetadataLog=%temp%\tor_size_%random%_%random%.log"
%proxyWget% --spider --server-response --user-agent=%userAgent% --tries=3 --waitretry=5 --read-timeout=30 --timeout=30 "!urlTor!" --no-check-certificate >"!torMetadataLog!" 2>&1
for /f "tokens=2" %%S in ('findstr /r /c:"^[ ]*Length: [0-9][0-9]*" "!torMetadataLog!"') do set "torExpectedSize=%%S"
echo(!torExpectedSize!| findstr /r /x "[1-9][0-9]*" >nul || set "torExpectedSize="
if not defined torExpectedSize goto :TorSizeLookupFailed
del /f /q "!torMetadataLog!" >nul 2>nul

:: 调用 wget 开始下载
if not exist "%~dp0%thisMonth%\" mkdir "%thisMonth%"
set "torStagingFile=%~dp0%thisMonth%\!torName!"
call :DownloadTorFile "!torStagingFile!" "!urlTor!"
if errorlevel 1 (
    goto :TorDownloadFailed
)

if not "!torDownloadComplete!"=="true" goto :TorDownloadFailed

if not exist "%downloadDirResolved%" md "%downloadDirResolved%" >nul
xcopy "!torStagingFile!" "%downloadDirResolved%\" /f /r /y >nul 2>nul
call :IsTorFileComplete "%downloadDirResolved%\!torName!"
if errorlevel 1 goto :TorCopyFailed

::删除多余文件
call :de

PowerShell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0bin\confirm_with_countdown.ps1" -Message "Tor Browser 已下完成，10 秒后自动退出" -Seconds 10 -CountdownOnly
exit
:: #===== 洋葱 ===== 下载结束 ==========#

:TorVersionLookupFailed
echo.
echo 无法获取 Tor Browser 官方版本和下载地址，下载尚未开始。
echo 请检查网络或代理设置后重试。
%itIsStop:"=%
exit /b 1

:TorSizeLookupFailed
echo.
echo 无法获取官方文件大小，下载尚未开始。
echo 请检查网络或代理设置后重试。
echo 诊断日志已保留：!torMetadataLog!
%itIsStop:"=%
exit /b 1

:TorDownloadFailed
echo.
echo 下载未完成，文件大小尚未达到官方预期大小。
echo 临时文件已保留，下次可继续下载。
%itIsStop:"=%
exit /b 1

:TorCopyFailed
echo.
echo 复制失败，目标文件大小与官方预期大小不一致。
echo 临时文件已保留，请检查目标目录后重试。
%itIsStop:"=%
exit /b 1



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

:: 检查 curl 是否存在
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




:: #========== 获取 Tor 版本信息 ==========#
:GetTorVersion
set "final_num="
set "urlTor="
if "%~1"=="64" (set "torArch=x86_64") else if "%~1"=="32" (set "torArch=i686") else exit /b 1
set "torReleaseFile=%temp%\tor_release_%random%_%random%.json"
set "torReleaseResult=%temp%\tor_release_%random%_%random%.txt"
set "torReleaseUrl=https://aus1.torproject.org/torbrowser/update_3/release/download-windows-%torArch%.json"
"%~dp0bin\curl\curl.exe" --fail --location --silent --show-error --connect-timeout 30 --max-time 60 --retry 2 --output "%torReleaseFile%" "%torReleaseUrl%"
if errorlevel 1 goto :TorReleaseFailed
PowerShell.exe -NoProfile -Command "$ErrorActionPreference = 'Stop'; try { $j = Get-Content -LiteralPath $env:torReleaseFile -Raw | ConvertFrom-Json; $v = [string]$j.version; $u = [string]$j.binary; $uri = [Uri]$u; $n = [IO.Path]::GetFileName($uri.AbsolutePath); if ($v -notmatch '^[0-9]+(\.[0-9]+){2,3}$' -or $uri.Scheme -cne 'https' -or $uri.Host -cne 'dist.torproject.org' -or -not $n.EndsWith('.exe')) { exit 1 }; [IO.File]::WriteAllLines($env:torReleaseResult, [string[]]@($v + '|' + $u + '|' + $n), [Text.Encoding]::ASCII) } catch { exit 1 }"
if errorlevel 1 goto :TorReleaseFailed
for /f "usebackq tokens=1-3 delims=|" %%V in ("%torReleaseResult%") do (set "final_num=%%V" & set "urlTor=%%W" & set "torName=%%X")
if not defined final_num goto :TorReleaseFailed
if not defined urlTor goto :TorReleaseFailed
if not defined torName goto :TorReleaseFailed
del /f /q "%torReleaseFile%" "%torReleaseResult%" >nul 2>nul

set pth=C:\software\Tor Browser\Browser
set ver=0
if exist "%pth%\tbb_version.json" (
for /F "tokens=2 delims=:," %%a in ('type "%pth%\tbb_version.json" ^| findstr /i "version"') do (
    set ver=%%a
	)
)
set ver=%ver:"=%

if "%final_num%"=="%ver%" (goto :1) else (goto :2)

:1
echo.
echo.检测到要下载的 Tor Browser最新版本号为%final_num%，与系统中所安装的版本相同
echo.
choice /t 10 /c YN /d N /m 是否继续下载，10秒后自动取消下载
if errorlevel 2 exit /b 2

exit /b 0

:2
echo.
echo.检测到要下载的 Tor Browser最新版本号为%final_num%
echo.
choice /t 10 /c YN /d Y /m 是否继续下载，10秒后自动开始下载
if errorlevel 2 exit /b 2

exit /b 0

:: #===== Tor ===== 获取版本信息结束 ==========#



:TorReleaseFailed
echo 官方元数据获取或校验失败：%torReleaseUrl%
if exist "%torReleaseFile%" echo 诊断文件：%torReleaseFile%
if exist "%torReleaseResult%" del /f /q "%torReleaseResult%" >nul 2>nul
exit /b 1

:: #========== 检查是否存在同名文件 ==========#
:CheckFileName

set fileName=
if exist "%~1" (
	cls & echo.
	for /f "delims=" %%i in ("%~1") do set fileName=%%~nxi
	echo %thisMonth% 文件夹下已经存在 !fileName! & echo. 
	choice /t 10 /c YN /d Y /m 继续下载会将其覆盖，是否继续下载，十秒后自动开始下载
	if !errorlevel!==2 goto begin2
	del /f /q "%~1" 2>nul
)

goto :eof
:: #========== 检查是否存在同名文件 ==========#




:: #========== 下载并自动续传 Tor ==========#
:DownloadTorFile

set "torDownloadComplete=false"
set "downloadTarget=%~1"
set "downloadUrl=%~2"
for /l %%R in (1,1,10) do (
    echo.
    echo 第 %%R 次下载/续传 Tor Browser...
    %proxyWget% -c -P"%~dp0%thisMonth%" --user-agent=%userAgent% --tries=3 --waitretry=5 --read-timeout=30 --timeout=30 "!downloadUrl!" --no-check-certificate
    call :IsTorFileComplete "!downloadTarget!"
    if !errorlevel!==0 (set "torDownloadComplete=true"&exit /b 0)
    echo 下载未完成，文件大小尚未达到官方预期大小，准备重新连接...
    ping -n 3 127.0.0.1 >nul
)

exit /b 1
:: #========== 下载并自动续传 Tor 结束 ==========#

:IsTorFileComplete

if not defined torExpectedSize exit /b 1
if not exist "%~1" exit /b 1
set "torActualSize=0"
for %%F in ("%~1") do set "torActualSize=%%~zF"
if "!torActualSize!"=="0" exit /b 1
if !torActualSize! EQU !torExpectedSize! exit /b 0
exit /b 1



:: #========== 静默检查单个软件数字签名 ==========#
:IsValidSig

PowerShell -NoProfile -Command "& { $sig=Get-AuthenticodeSignature '%~1'; if ( $sig.Status -eq 'Valid' ){ exit 0 } else { exit 1 } }"

goto :eof
:: #=====  静默数字签名 ===== 检查结束 ==========#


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

:: 检查 curl 是否存在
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



