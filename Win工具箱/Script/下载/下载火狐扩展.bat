:版本:01
@echo off & cd /d %~dp0

color 0a

SetLocal EnableDelayedExpansion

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


pushd %~dp0
title 下载火狐扩展
MODE CON: COLS=60 LINES=23

:: 初始化
set http_proxy=
set https_proxy=

:: 设置代理
call :SetProxy
cls

:menu
cls
echo.
echo.
echo    下载火狐扩展
echo. ------------------------------------------
echo.
echo.     1. 火狐privacy扩展      2.火狐ublock扩展
echo.
echo.     3.火狐noscript扩展      4. 火狐single-file扩展
echo.
echo.     5.火狐user-agent扩展    6. 火狐fdm扩展
echo.
echo.     7. 火狐idm扩展       8. 我想要一次下载多个
echo.
echo.     0.退出    
echo. 
echo. ------------------------------------------
echo.

choice /c 123456780 /m "请输入数字:"
if %errorlevel%==1 call :1
if %errorlevel%==2 call :2
if %errorlevel%==3 call :3
if %errorlevel%==4 call :4
if %errorlevel%==5 call :5
if %errorlevel%==6 call :6
if %errorlevel%==7 call :7
if %errorlevel%==8 call :DownloadMultiple
if %errorlevel%==9 exit
goto :menu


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

:1
cls
set ver=privacy-badger17
:: 下载privacy-badger17扩展版本网页
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul
%proxyWget% --user-agent=%userAgent% --tries=10 https://addons.mozilla.org/zh-TW/firefox/addon/privacy-badger17/ --no-check-certificate

ren "index.html" releases >nul 2>nul

dir /b /a-d releases >nul 2>nul && (echo 火狐扩展版本显示网页已下载！ & ping -n 1 127.0.0.1 >nul) || (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :1)

PowerShell.exe -ExecutionPolicy Bypass -Command "$content = Get-Content -Path '%~dp0releases'; $regex = 'https://addons\.mozilla\.org/firefox/downloads/file/\d+/\S+\.xpi'; $matches = $content | Select-String -Pattern $regex -AllMatches; $matches.Matches.Value | Out-File -FilePath '%~dp0temp.txt'"

timeout /t 1 >nul
::獲取火狐扩展下載鏈接
for /f "tokens=* delims= " %%k in ('type temp.txt') do (set urlfirefoxex=%%k)
del temp* >nul 2>nul
del releases >nul 2>nul
if not defined urlfirefoxex (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :1)
goto :firefoxex

:2
cls
set ver=ublock-origin
:: 下载ublock-origin扩展版本网页
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul
%proxyWget% --user-agent=%userAgent% --tries=10 https://addons.mozilla.org/zh-TW/firefox/addon/ublock-origin/ --no-check-certificate

ren "index.html" releases >nul 2>nul

dir /b /a-d releases >nul 2>nul && (echo 火狐扩展版本显示网页已下载！ & ping -n 1 127.0.0.1 >nul) || (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :2)

PowerShell.exe -ExecutionPolicy Bypass -Command "$content = Get-Content -Path '%~dp0releases'; $regex = 'https://addons\.mozilla\.org/firefox/downloads/file/\d+/\S+\.xpi'; $matches = $content | Select-String -Pattern $regex -AllMatches; $matches.Matches.Value | Out-File -FilePath '%~dp0temp.txt'"

timeout /t 1 >nul
::獲取火狐扩展下載鏈接
for /f "tokens=* delims= " %%k in ('type temp.txt') do (set urlfirefoxex=%%k)
del temp* >nul 2>nul
del releases >nul 2>nul
if not defined urlfirefoxex (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :2)
goto :firefoxex

:3
cls
set ver=noscript
:: 下载noscript扩展版本网页
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul
%proxyWget% --user-agent=%userAgent% --tries=10 https://addons.mozilla.org/zh-TW/firefox/addon/noscript/ --no-check-certificate

ren "index.html" releases >nul 2>nul

dir /b /a-d releases >nul 2>nul && (echo 火狐扩展版本显示网页已下载！ & ping -n 1 127.0.0.1 >nul) || (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :3)

PowerShell.exe -ExecutionPolicy Bypass -Command "$content = Get-Content -Path '%~dp0releases'; $regex = 'https://addons\.mozilla\.org/firefox/downloads/file/\d+/\S+\.xpi'; $matches = $content | Select-String -Pattern $regex -AllMatches; $matches.Matches.Value | Out-File -FilePath '%~dp0temp.txt'"

timeout /t 1 >nul
::獲取火狐扩展下載鏈接
for /f "tokens=* delims= " %%k in ('type temp.txt') do (set urlfirefoxex=%%k)
del temp* >nul 2>nul
del releases >nul 2>nul
if not defined urlfirefoxex (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :3)
goto :firefoxex

:4
cls
set ver=single-file
:: 下载single-file扩展版本网页
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul
%proxyWget% --user-agent=%userAgent% --tries=10 https://addons.mozilla.org/zh-TW/firefox/addon/single-file/ --no-check-certificate

ren "index.html" releases >nul 2>nul

dir /b /a-d releases >nul 2>nul && (echo 火狐扩展版本显示网页已下载！ & ping -n 1 127.0.0.1 >nul) || (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :4)

PowerShell.exe -ExecutionPolicy Bypass -Command "$content = Get-Content -Path '%~dp0releases'; $regex = 'https://addons\.mozilla\.org/firefox/downloads/file/\d+/\S+\.xpi'; $matches = $content | Select-String -Pattern $regex -AllMatches; $matches.Matches.Value | Out-File -FilePath '%~dp0temp.txt'"

timeout /t 1 >nul
::獲取火狐扩展下載鏈接
for /f "tokens=* delims= " %%k in ('type temp.txt') do (set urlfirefoxex=%%k)
del temp* >nul 2>nul
del releases >nul 2>nul
if not defined urlfirefoxex (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :4)
goto :firefoxex

:5
cls
set ver=user-agent
:: 下载user-agent扩展版本网页
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul
%proxyWget% --user-agent=%userAgent% --tries=10 https://addons.mozilla.org/zh-TW/firefox/addon/user-agent-string-switcher/ --no-check-certificate

ren "index.html" releases >nul 2>nul

dir /b /a-d releases >nul 2>nul && (echo 火狐扩展版本显示网页已下载！ & ping -n 1 127.0.0.1 >nul) || (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :5)

PowerShell.exe -ExecutionPolicy Bypass -Command "$content = Get-Content -Path '%~dp0releases'; $regex = 'https://addons\.mozilla\.org/firefox/downloads/file/\d+/\S+\.xpi'; $matches = $content | Select-String -Pattern $regex -AllMatches; $matches.Matches.Value | Out-File -FilePath '%~dp0temp.txt'"

timeout /t 1 >nul
::獲取火狐扩展下載鏈接
for /f "tokens=* delims= " %%k in ('type temp.txt') do (set urlfirefoxex=%%k)
del temp* >nul 2>nul
del releases >nul 2>nul
if not defined urlfirefoxex (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :5)
goto :firefoxex

:6
cls
set ver=fdm
:: 下载fdm扩展版本网页
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul
%proxyWget% --user-agent=%userAgent% --tries=10 https://addons.mozilla.org/zh-TW/firefox/addon/free-download-manager-addon/ --no-check-certificate

ren "index.html" releases >nul 2>nul

dir /b /a-d releases >nul 2>nul && (echo 火狐扩展版本显示网页已下载！ & ping -n 1 127.0.0.1 >nul) || (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :6)

PowerShell.exe -ExecutionPolicy Bypass -Command "$content = Get-Content -Path '%~dp0releases'; $regex = 'https://addons\.mozilla\.org/firefox/downloads/file/\d+/\S+\.xpi'; $matches = $content | Select-String -Pattern $regex -AllMatches; $matches.Matches.Value | Out-File -FilePath '%~dp0temp.txt'"

timeout /t 1 >nul
::獲取火狐扩展下載鏈接
for /f "tokens=* delims= " %%k in ('type temp.txt') do (set urlfirefoxex=%%k) >nul 2>nul
del temp* >nul 2>nul
del releases >nul 2>nul
if not defined urlfirefoxex (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :6)
goto :firefoxex

:7
cls
set ver=idm
:: 下载idm扩展版本网页
if exist "releases" del /f /q "releases" >nul 2>nul
del /f /q temp* >nul 2>nul
%proxyWget% --user-agent=%userAgent% --tries=10 https://addons.mozilla.org/zh-TW/firefox/addon/tonec-idm-integration-module/ --no-check-certificate

ren "index.html" releases >nul 2>nul

dir /b /a-d releases >nul 2>nul && (echo 火狐扩展版本显示网页已下载！ & ping -n 1 127.0.0.1 >nul) || (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :7)

PowerShell.exe -ExecutionPolicy Bypass -Command "$content = Get-Content -Path '%~dp0releases'; $regex = 'https://addons\.mozilla\.org/firefox/downloads/file/\d+/\S+\.xpi'; $matches = $content | Select-String -Pattern $regex -AllMatches; $matches.Matches.Value | Out-File -FilePath '%~dp0temp.txt'"

timeout /t 1 >nul
::獲取火狐扩展下載鏈接
for /f "tokens=* delims= " %%k in ('type temp.txt') do (set urlfirefoxex=%%k)
del temp* >nul 2>nul
del releases >nul 2>nul
if not defined urlfirefoxex (echo 火狐扩展版本显示网页下载失败，将重新下载！ & ping -n 3 127.0.0.1 >nul &goto :7)
goto :firefoxex

:: #========== 打包下载 ==========#
:DownloadMultiple
echo.
set /p item=你希望下载哪些呢？请输入其序号：
if "%item%"=="" goto menu
if "%item%"=="8" goto menu
if "%item%"=="0" exit
cls
echo.________________________________
:: 重置 ## 变量
for /l %%i in (0,1,100) do set ##%%i=
cls
echo.________________________________
set num=0
:: 将代码定义为变量，减少冗余代码
set cmdOne="echo %%item%% | find"
set cmdTwo=">nul && (set /a num+=1 & set ##^!num^!="

:: 获取要下载的标签
%cmdOne:"=% "1" %cmdTwo:"=%"call :1" & echo.& echo.火狐privacy扩展)
%cmdOne:"=% "2" %cmdTwo:"=%"call :2" & echo.& echo.火狐ublock扩展)
%cmdOne:"=% "3" %cmdTwo:"=%"call :3" & echo.& echo.火狐noscript扩展)
%cmdOne:"=% "4" %cmdTwo:"=%"call :4" & echo.& echo.火狐single-file扩展)
%cmdOne:"=% "5" %cmdTwo:"=%"call :5" & echo.& echo.火狐user-agent扩展)
%cmdOne:"=% "6" %cmdTwo:"=%"call :6" & echo.& echo.火狐fdm扩展)
%cmdOne:"=% "7" %cmdTwo:"=%"call :7" & echo.& echo.火狐idm扩展)
echo.________________________________
echo. & echo.我们将为你下载以上内容，
echo. & echo.五秒钟后自动开始下载...
timeout /t 5
cls

:: 开始下载
set itIsStop=""
set downloadIncomplete=0
for /f "tokens=1* delims==" %%A in ('set ##') do (
	set cmdlte=%%B
	!cmdlte:"=!
	if errorlevel 1 set downloadIncomplete=1
	ping 127.1 -n 3 >nul
)

cls
if "!downloadIncomplete!"=="1" (echo. & echo.所选扩展下载未全部完成，) else (echo. & echo.所选扩展全部下载完成！)
echo. & echo.5秒后自动返回...
timeout /t 5

if "!downloadIncomplete!"=="1" exit /b 1
exit /b 0
:: #==== 打包下载 ====== 结束 ==========#

:: #========== 下载 火狐扩展 ==========#
:firefoxex

ping 127.1 -n 2 >nul
cls
echo.

:: 调用 wget 开始下载
if not exist "%~dp0%thisMonth%\" mkdir "%thisMonth%"
%proxyWget% -c -P"%~dp0%thisMonth%" --user-agent=%userAgent% --tries=10 %urlfirefoxex% --no-check-certificate
if errorlevel 1 goto :DownloadFailed
for %%F in ("%urlfirefoxex%") do set "artifactName=%%~nxF"
set "stageFile=%~dp0%thisMonth%\%artifactName%"
if not exist "%stageFile%" goto :DownloadFailed
for %%F in ("%stageFile%") do if %%~zF LEQ 0 goto :DownloadFailed

if not exist "%downloadDirResolved%" md "%downloadDirResolved%" >nul
xcopy "%stageFile%" "%downloadDirResolved%\" /f /r /y >nul 2>nul
if errorlevel 1 goto :DownloadFailed
set "finalFile=%downloadDirResolved%\%artifactName%"
if not exist "%finalFile%" goto :DownloadFailed
for %%F in ("%finalFile%") do if %%~zF LEQ 0 goto :DownloadFailed

echo %ver% 扩展已下载完成,5秒后自动返回
timeout /t 5

::删除多余文件
call :de

goto :eof

:: #===== 扩展===== 下载结束 ==========#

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

:eof
