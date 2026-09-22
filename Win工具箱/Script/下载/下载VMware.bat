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
if errorlevel 1 exit /b 1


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
set "urlvmware="
set "filename="
set "final_num="
set "vmwLatestUrl=https://github.com/201853910/VMwareWorkstation/releases/latest"
set "vmwTagFile=%temp%\vmw_tag_%random%_%random%.txt"
set "vmwListFile=%temp%\vmw_list_%random%_%random%.html"
set "vmwVerFile=%temp%\vmw_ver_%random%_%random%.txt"
set "vmwCurl=%~dp0bin\curl\curl.exe"
if not exist "%vmwCurl%" (
    echo 缺少随包 curl，无法获取版本信息。
    echo 请检查 bin\curl 目录是否完整。
    exit /b 1
)
del /f /q "%vmwTagFile%" "%vmwListFile%" "%vmwVerFile%" >nul 2>nul
for /l %%T in (1,1,3) do (
    if not defined urlvmware (
        echo.
        echo 正在获取VMware版本信息 第%%T次/共3次...
"%vmwCurl%" -k --fail --location --silent --show-error --connect-timeout 20 --max-time 60 --retry 1 --user-agent %userAgent% --output nul --write-out "%%{url_effective}" "%vmwLatestUrl%" > "%vmwTagFile%" 2>nul
        if not errorlevel 1 (
            if exist "%vmwTagFile%" (
                set "vmwTag="
                for /f "tokens=7 delims=/" %%G in ('type "%vmwTagFile%" 2^>nul') do set "vmwTag=%%G"
                if defined vmwTag (
"%vmwCurl%" -k --fail --location --silent --show-error --connect-timeout 20 --max-time 60 --retry 1 --user-agent %userAgent% --output "%vmwListFile%" "https://github.com/201853910/VMwareWorkstation/releases/tag/!vmwTag!"
                    if not errorlevel 1 (
                        if exist "%vmwListFile%" (
                            PowerShell.exe -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; try { $t=[string]$env:vmwTag; $h=Get-Content -Raw -LiteralPath $env:vmwListFile; $rx='releases/download/'+$t+'/(\S+?\.exe)'; $m=[regex]::Matches($h,$rx); $c=@($m|ForEach-Object{$_.Groups[1].Value}|Where-Object{$_ -match '(?i)VMware-.*Full.*\.exe$'}); if($c.Count -eq 0){exit 1}; $b=$c|Sort-Object{[int]([regex]::Match($_,'(\d+)\.exe$').Groups[1].Value)},{$_} -Descending|Select-Object -First 1; $u='https://github.com/201853910/VMwareWorkstation/releases/download/'+$t+'/'+$b; $v=$b -replace '(?i)^VMware-.*Full-','' -replace '\.exe$',''; ($b+'|'+$u+'|'+$v)|Set-Content -Encoding ascii -LiteralPath $env:vmwVerFile } catch { exit 1 }"
                            if not errorlevel 1 (
                                if exist "%vmwVerFile%" (
                                    for /f "usebackq tokens=1-3 delims=|" %%A in ("%vmwVerFile%") do (
                                        set "filename=%%A"
                                        set "urlvmware=%%B"
                                        set "final_num=%%C"
                                    )
                                )
                            )
                        )
                    )
                )
            )
        )
        if not defined urlvmware (
            del /f /q "%vmwVerFile%" >nul 2>nul
            if %%T LSS 3 ping -n 4 127.0.0.1 >nul
        )
    )
)
echo(!filename!| findstr /i /r /x ".*\.exe" >nul || set "filename="
echo(!urlvmware!| findstr /c:"releases/download/" >nul || set "urlvmware="
if not defined urlvmware goto :vmwareVersionFailed
if not defined filename goto :vmwareVersionFailed
if not defined final_num goto :vmwareVersionFailed
del /f /q "%vmwTagFile%" "%vmwListFile%" "%vmwVerFile%" >nul 2>nul
set "vmwLatestUrl="
set "vmwTagFile="
set "vmwListFile="
set "vmwVerFile="
set "vmwCurl="
set "vmwTag="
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
:vmwareVersionFailed
echo.
echo 无法获取VMware官方版本信息，下载未开始。
echo 失败资源：GitHub 版本发布页；可能原因：网络/代理异常或页面结构变化。
echo 建议检查网络与代理配置后重试，列表文件已保留：%vmwListFile%
echo.
pause
exit /b 1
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

PowerShell -Command "& { $item = dir '%~1';Write-Host "`n正在检查 $($item.Name) 的数字签名...";$sig=Get-AuthenticodeSignature $item.FullName;if ( $sig.Status -eq 'Valid' ){Write-Host "`n此数字签名正常" -ForegroundColor Green;exit 0} else {Write-Host "`n此数字签名异常" -ForegroundColor Red;exit 1}}"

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
if not exist "%~dp0bin\curl\curl.exe" (
	echo. & echo.缺少 bin\curl 目录下的 curl.exe 程序
	echo. & echo.不能正常使用吧！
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
