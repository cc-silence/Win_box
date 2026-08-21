@ECHO off
:版本:01
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\tor-exp*.gz" "%userprofile%\Desktop\" /r /y >nul 2>nul
::update 2022-03-26
mode con: cols=65 lines=20
set pth=%userprofile%\Desktop
cd %pth%
:Begin
COLOR 0A
cls
echo  ==================tor管理器脚本更新说明==================
echo.
echo      此批处理用于更新A/C/B/单虚拟机，的Tor管理器内核。使用
echo.
echo  此脚本前，请将下载好的新版Tor压缩包，与批处理拷贝在同一路
echo.     
echo. 径下，不然的话批处理会报错。
echo. 
echo  注：Tor管理器必须是放在C:\software目录下，脚本才可执行成
echo.
echo  功。此脚本同时还支持32/64位的tor核心！
echo  =========================================================
echo.

::检测当前目录下是否有tor内核压缩包
dir /a-d /b tor-exp*.gz >nul 2>nul
if errorlevel 1 (
  cls &color 4e
  echo.
  echo 未检测到最新tor 内核压缩包，请保持下载下来的原始名称，否则可能识别不到！ 
  echo.
  cd /d "%userprofile%"
  pause
  exit
)

::检测系统内是否安装7z软件，如果没有请手动安装7z后再运行此脚本。
if not exist "C:\Program Files\7-Zip\7z.exe" (
      echo 请先安装7z软件，之后再运行此脚本。
      echo.
      echo 现在请按任意键退出此脚本。
      pause >nul
      goto :eof
)

cls
::杀死进程
:shasijincheng
taskkill /f /im tor.exe >nul 2>nul
    SET Process=tor.exe
    CALL :KillProcess
taskkill /f /im tormanager.exe >nul 2>nul
taskkill /f /im polipo.exe >nul 2>nul
taskkill /f /im privoxy.exe >nul 2>nul

::更新simproxy内的tor内核程序
if exist "C:\Software\simproxy\simproxy.exe" (
echo.
echo 正在更新simproxy内的tor内核程序
echo.
"C:\Program Files\7-Zip\7z.exe" x -y "tor-exp*.gz" -O"%pth%" >nul 2>nul
"C:\Program Files\7-Zip\7z.exe" x -y "tor-exp*.tar" -O"%pth%" >nul 2>nul
rd /s /q "C:\software\simproxy\proxy\tor\data" >nul 2>nul & md "C:\software\simproxy\proxy\tor\data" >nul 2>nul
rd /s /q "C:\software\simproxy\proxy\tor\tor" >nul 2>nul & md "C:\software\simproxy\proxy\tor\tor" >nul 2>nul
xcopy "%pth%\tor\*.*" "C:\software\simproxy\proxy\tor\tor" /y /e >nul 2>nul
xcopy "%pth%\data\*.*" "C:\software\simproxy\proxy\tor\data" /y /e >nul 2>nul
del /f /q "%pth%\tor-*.tar" >nul 2>nul
rd /s /q "%pth%\tor" >nul 2>nul
rd /s /q "%pth%\data" >nul 2>nul
echo.
echo  simproxy的tor内核程序已更新完成
echo.
timeout /t 3
goto :tormanager
) else (
echo.
echo 检测到未安装simproxy，将不会更新simproxy中的tor内核
echo.
timeout /t 5
goto :tormanager
)


:tormanager
::检测tor管理器是否安装在指定目录下
if not exist "C:\software\tormanager*" (
     echo.
      echo 检测到未安装tor管理器，将不会更新tor管理器中的内核
      echo.
      echo 5秒后自动退出
      rd /s /q "%pth%\tor" >nul 2>nul
      rd /s /q "%pth%\data" >nul 2>nul
      del /f /q "%pth%\tor-*.gz" >nul 2>nul
      del /f /q "%pth%\tor-*.tar" >nul 2>nul
      timeout /t 5
      exit
      goto :eof
) 
for /F "tokens=*" %%i in ('dir /a /b "C:\software" ^| findstr /i "tormanager"') do (
	echo %%i >nul
	ren "C:\software\%%i" tormanager >nul 2>nul)

::判断系统内安装的是哪种tor管理器
if exist "C:\software\tormanager\unicodedata.pyd" (goto updatetor) else (goto updatetor1)

cls
:updatetor
::删除旧版tor内核
echo.
echo 正在删除旧版tor管理器内核
del /f /q "C:\software\tormanager\tor\*.dll" >nul 2>nul
del /f /q "C:\software\tormanager\tor\*.exe" >nul 2>nul
rd /s /q "C:\software\tormanager\tor\pluggable_transports" >nul 2>nul
echo.
echo 旧版内核删除成功。
ping -n 3 127.0.0.1 >nul
echo.
echo 正在解压tor内核压缩包......
ping -n 3 127.0.0.1 >nul

::开始解压新版tor压缩包
"C:\Program Files\7-Zip\7z.exe" x -y "%pth%\tor-exp*.gz" -O"%pth%" >nul 2>nul
"C:\Program Files\7-Zip\7z.exe" x -y "%pth%\tor-exp*.tar" -O"%pth%" >nul 2>nul
echo.
echo tor压缩包解压成功！
ping -n 3 127.0.0.1 >nul
echo.
echo 正在复制tor主程序到软件安装目录下......

::echo 复制新版tor程序到指定目录下
:copynewtor
xcopy "%pth%\tor\*.*" "C:\software\tormanager\tor" /y /e >nul 2>nul
xcopy "%pth%\data\*.*" "C:\software\tormanager\tor" /y /e >nul 2>nul
echo.
echo tor主程序复制成功。
cls
echo.
echo 新版tor管理器所有程序更新完成，接下来会
echo.
echo 询问是否添加防火墙规则，请根据提示操作！
ping -n 5 127.0.0.1 >nul
goto deletetorfile


:updatetor1
::判断Tor管理器安装目录，如果tormanager、tormanager2.7都存在，则跳转到修改文件夹标签，反之则跳转到删除旧版tor内核文件。
if exist "C:\software\tormanager" (if exist "C:\software\tormanager*" (goto gedit) else (goto deleteoldtor))

:gedit
ren "C:\software\tormanager2.7" tormanager >nul 2>nul

:deleteoldtor
::检测tor管理器主程序是否在C:\software目录下
if not exist "C:\software\tormanager\tormanager.exe" (
      cls
	  echo.
      echo 未检测到tor管理器主程序，请先将主程序复制到C:\software目录下
      echo.
      echo 现在请按任意键退出此脚本。
      pause >nul
      goto :eof
) 
del /f /q "C:\software\tormanager\App\*.dll" >nul 2>nul
del /f /q "C:\software\tormanager\App\tor*.exe" >nul 2>nul
del /f /q "C:\software\tormanager\App\priv*.exe" >nul 2>nul
rd /s /q "C:\software\tormanager\App\pluggable_transports" >nul 2>nul
rd /s /q "%AppData%\Tor"  >nul 2>nul
del "%userprofile%\desktop\tormanager*.*" >nul 2>nul
echo.
echo 旧版内核删除成功。
ping -n 3 127.0.0.1 >nul
echo.
echo 正在解压tor内核压缩包......
ping -n 3 127.0.0.1 >nul

::开始解压新版tor压缩包
"C:\Program Files\7-Zip\7z.exe" x -y "%pth%\tor-exp*.gz" -O"%pth%" >nul 2>nul
"C:\Program Files\7-Zip\7z.exe" x -y "%pth%\tor-exp*.tar" -O"%pth%" >nul 2>nul
echo.
echo tor压缩包解压成功！
ping -n 3 127.0.0.1 >nul
echo.
echo 正在复制tor主程序到软件安装目录下......
::echo 复制新版tor程序到指定目录下
:movenewtor
xcopy "%pth%\Tor\*.*" "C:\software\tormanager\App" /y /e >nul 2>nul
echo.
echo tor主程序复制成功。

ping -n 1 127.0.0.1 >nul
::判断tor管理器主链路，如果主链路存在，则复制数据库文件到主链路的文件夹；不存在的话，就会跳转到下一个报错标签。
:zhulianlu
if not exist "C:\software\tormanager\Data\Tor" (
       goto :qingdakaiguanliqipeizhilianlu
) else (
copy /y "%pth%\Data\geoip" "C:\software\tormanager\Data\Tor\geoip" >nul 2>nul
)
::拷贝gepio6文件到用户目录下
mkdir "%AppData%\Tor"  >nul 2>nul
copy /y "%pth%\Data\geoip6" "%AppData%\Tor\geoip6" >nul 2>nul
cls
echo.
echo 新版tor管理器所有程序更新完成，接下来会
echo.
echo 询问是否添加防火墙规则，请根据提示操作！
ping -n 5 127.0.0.1 >nul
echo.

::删除当前路径下的tor压缩包和解压出来的文件。
:deletetorfile
rd /s /q "%pth%\tor" >nul 2>nul
rd /s /q "%pth%\data" >nul 2>nul
del /f /q "%pth%\tor-*.gz" >nul 2>nul
del /f /q "%pth%\tor-*.tar" >nul 2>nul


:setSecurityRule
cls
echo.
echo ==============================================================
echo.
echo       是否给Tor管理器添加防火墙出站规则？
echo.
echo   如果是A/C机，请选Y，(选Y会保留防火墙现有规则并添加新规则);
echo.
echo   如果是B/单虚拟机，请选择N，(选N会关闭此脚本，因为B机tor管理器
echo.
echo   不需要添加防火墙出站规则)，如果15秒内不作任何操作，会自动选择
echo.
echo   为不添加防火墙规则。
echo.
echo ==============================================================
choice /c yn /t 15 /m "请输入选择(15秒后自动跳过)：" /d n
if "%errorlevel%"=="1" goto addRule
if "%errorlevel%"=="2" goto cancelSetRule

:addRule
cls
echo. &echo 接下来将以管理员身份进行添加防火墙规则！
ping -n 5 127.0.0.1 >nul
:: -----------------检测管理员权限----------------------
(
echo @echo off
echo pushd %%~dp0
echo color 1E
echo set file=%%temp%%\s.sys.vbs
echo Reg.exe query "HKU\S-1-5-19\Environment" ^> nul 2^>nul
echo If Not %%ERRORLEVEL%% EQU 0 ^(
echo   echo Set UAC = CreateObject^("Shell.Application"^^^) ^> %%file%%
echo   echo UAC.ShellExecute "%%~f0", "", "", "runas", 1 ^>^> %%file%%
echo   start "" /WAIT %%file%%
echo   del /f %%file%% ^>nul 2^>^&1
echo   exit /b
echo ^)
echo echo. 
echo echo 防火墙放行A/C机的Tor管理器程序
echo ::放行Tor管理器程序
echo if exist "C:\software\tormanager\App\tor.exe" netsh advfirewall firewall add rule name="C:\software\tormanager\App\tor.exe" program="C:\software\tormanager\App\tor.exe" profile=public dir=out action=allow enable=yes ^>nul
echo if exist "C:\software\tormanager\tor\tor.exe" netsh advfirewall firewall add rule name="C:\software\tormanager\tor\tor.exe" program="C:\software\tormanager\tor\tor.exe" profile=public dir=out action=allow enable=yes ^>nul
echo echo.
echo echo 完成，5秒后自动退出，就可以使用Tor管理器了！
echo timeout /t 5
echo del /f /q "%~dp0\addFirewallRule.bat" ^>nul 2^>nul
echo exit /b
)>"%~dp0\addFirewallRule.bat"
call "%~dp0\addFirewallRule.bat"

goto kuaijiefangshi
exit /b

:cancelSetRule
cls
echo.
echo tor管理器更新完成，10秒后自动退出！
goto kuaijiefangshi
timeout /t 5
exit /b



:qingdakaiguanliqipeizhilianlu
cls
echo.
echo  =======================报错说明=========================
echo.
echo     您的Tor管理器没有更新成功。原因可能是C盘software目录
echo.
echo  下没有tor管理器软件。请手动安装Tor管理器,之后再使用脚
echo.
echo  本来更新tor管理器内核。	 
echo.	 
echo  ========================================================
echo 请按任意键退出此脚本。
:deletetorfile2
rd /s /q "%pth%\tor" >nul 2>nul
rd /s /q "%pth%\data" >nul 2>nul
del /f /q "%pth%\tor-*.gz" >nul 2>nul
del /f /q "%pth%\tor-*.tar" >nul 2>nul
pause>nul
goto :eof



:kuaijiefangshi
set Program=C:\software\tormanager\tormanager.exe

::设置快捷方式名称（必选）
set LnkName=tormanager

::设置程序的工作路径，一般为程序主目录，此项若留空，脚本将自行分析路径
set WorkDir=

::设置快捷方式显示的说明（可选）
::set Desc=这是我的个人程序。

if not defined WorkDir call:GetWorkDir "%Program%"
(echo Set WshShell=CreateObject("WScript.Shell"^)
echo strDesKtop=WshShell.SpecialFolders("DesKtop"^)
echo Set oShellLink=WshShell.CreateShortcut(strDesKtop^&"\%LnkName%.lnk"^)
echo oShellLink.TargetPath="%Program%"
echo oShellLink.WorkingDirectory="%WorkDir%"
echo oShellLink.WindowStyle=1
echo oShellLink.Description="%Desc%"
echo oShellLink.Save)>makelnk.vbs
echo.
echo 桌面快捷方式创建成功！
makelnk.vbs
ping -n 2 127.0.0.1 >nul
del /f /q makelnk.vbs
timeout /t 5
exit /b
goto :eof
:GetWorkDir
set WorkDir=%~dp1
set WorkDir=%WorkDir:~,-1%
goto :eof

:KillProcess
REM --------------------关闭进程 开始--------------------
ECHO.
:CheckProcess
tasklist | findstr /b /i "%Process%" >nul && goto NoQuitProcess & goto KillProcessOver
:NoQuitProcess
echo 请关闭正在运行的tor程序再更新，请按任意键继续
pause >nul
exit
:KillProcessOver
ECHO.
REM --------------------关闭进程 结束--------------------
goto :eof