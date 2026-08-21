@echo off
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\idm*.exe" "%userprofile%\Desktop\" /r /y >nul 2>nul
CD %userprofile%\Desktop
title %~n0 & color 0a
MODE con: COLS=60 lines=28
copy /y idm*.exe %~dp0
cls
setlocal EnableDelayedExpansion

pushd %~dp0

Reg query "HKU\S-1-5-19\Environment" >nul 2>nul
If  %ERRORLEVEL% EQU 0 (
  color 4e
  echo 注意：在标准帐户下直接双击运行即可，不要右键以管理员身份运行！
  timeout /t 5 >nul 
  exit
)

for %%i in (idm*.exe) do set idm=%%i
if not defined idm echo 没有找到IDM安装包，请将IDM安装包和该批处理放在一起。& pause >nul & exit

echo 正在安装IDM，请稍候. . .
echo.
"%idm%" /skipdlgs

set t1=%time:~6,2%

:checksetup
set t2=%time:~6,2%
for /f "tokens=3 delims=:" %%a in ("%t2%") do set t2=%%a
if %t2% lss %t1% set /a t2=t2+60
set /a deltaTime=t2-t1
if %deltaTime% gtr 10 echo 操作被取消。请按任意键退出。&pause>nul &exit

::等待IDM安装程序启动
tasklist | findstr /i "IDMan.exe IDM1.tmp" >nul
if not %errorlevel%==0 timeout /t 1 >nul & goto :checksetup

::等待IDM安装完成
:checksetup1
tasklist | findstr /i "IDMan.exe IDM1.tmp" >nul
if %errorlevel%==0 timeout /t 1 >nul & goto :checksetup1

set t1=%time:~6,2%
set IDMPath=

:setIDMPath
set t2=%time:~6,2%
if %t2% lss %t1% set /a t2=t2+60
set /a deltaTime=t2-t1
if %deltaTime% gtr 50 echo 操作被取消。请按任意键退出。&pause>nul &exit

if exist "C:\Program Files\Internet Download Manager\IDMan.exe" set IDMPath=C:\Program Files\Internet Download Manager\IDMan.exe
if exist "C:\Program Files (x86)\Internet Download Manager\IDMan.exe" set IDMPath=C:\Program Files (x86^)\Internet Download Manager\IDMan.exe
if not defined IDMPath goto :setIDMPath

del "%userprofile%\Desktop\internet Download Manager.lnk" /s /q >nul 2>nul
::创建IDM快捷方式
(
echo Set WshShell = WScript.CreateObject("WScript.Shell"^)
echo strDesktop = WshShell.SpecialFolders("Desktop"^)
echo set oShellLink = WshShell.CreateShortcut(strDesktop ^& "\Internet Download Manager.lnk"^)
echo oShellLink.TargetPath = "%IDMPath%"
echo oShellLink.Arguments = "" 
echo oShellLink.WindowStyle = 1 
echo oShellLink.IconLocation = "%IDMPath%,0"
echo oShellLink.Description = "Internet Download Manager"
echo oShellLink.Save
)>IDMShortCut.vbs
cscript //nologo IDMShortCut.vbs
del IDMShortCut.vbs

echo 正在设置IDM，请稍候. . .

reg add "HKCU\Software\DownloadManager" /v LaunchOnStart /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v LanguageID /t REG_DWORD /d 0x804 /f >nul
reg add "HKCU\Software\DownloadManager" /v TipStartUp /t REG_DWORD /d 1 /f >nul
reg add "HKCU\Software\DownloadManager" /v TipFilePos /t REG_DWORD /d 0x80 /f >nul
reg add "HKCU\Software\DownloadManager" /v RunIEMonitor /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v bHDIShwd /t REG_DWORD /d 1 /f >nul
reg add "HKCU\Software\DownloadManager" /v UseHttpProxy /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v UseHttpsProxy /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v UseFtpProxy /t REG_DWORD /d 0 /f >nul
::reg add "HKCU\Software\DownloadManager" /v HttpProxy /t REG_SZ /d "127.0.0.1" /f >nul
::reg add "HKCU\Software\DownloadManager" /v HttpPort /t REG_SZ /d "1081" /f >nul
::reg add "HKCU\Software\DownloadManager" /v HttpsProxy /t REG_SZ /d "127.0.0.1" /f >nul
::reg add "HKCU\Software\DownloadManager" /v HttpsPort /t REG_SZ /d "1081" /f >nul
::reg add "HKCU\Software\DownloadManager" /v FtpProxy /t REG_SZ /d "127.0.0.1" /f >nul
::reg add "HKCU\Software\DownloadManager" /v FtpPort /t REG_SZ /d "1081" /f >nul
reg add "HKCU\Software\DownloadManager" /v SocksHost /t REG_SZ /d "127.0.0.1" /f >nul
reg add "HKCU\Software\DownloadManager" /v SocksPort /t REG_SZ /d "9141" /f >nul
reg add "HKCU\Software\DownloadManager" /v bUseSocks /t REG_DWORD /d 1 /f >nul
reg add "HKCU\Software\DownloadManager" /v SocksType /t REG_DWORD /d 5 /f >nul
reg add "HKCU\Software\DownloadManager" /v Socks5ProxyDNS /t REG_DWORD /d 1 /f >nul
reg add "HKCU\Software\DownloadManager" /v nProxyMode /t REG_DWORD /d 0x10 /f >nul
reg add "HKCU\Software\DownloadManager" /v kbUPFBoErfCD /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v ExceptionProxyServers /t REG_SZ /d "" /f >nul
reg add "HKCU\Software\DownloadManager" /v nHttpPrChbSt /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v nFtpPrChbSt /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v nHttpsPrChbSt /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v NewConnType /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v MaxConnectionsNumber /t REG_DWORD /d 0x8 /f >nul
reg add "HKCU\Software\DownloadManager" /v ComplDlgShowing /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v bQueueSelPnlOnDlLt /t REG_DWORD /d 1 /f >nul
reg add "HKCU\Software\DownloadManager" /v bQueueSelPnlOnGAL /t REG_DWORD /d 1 /f >nul
reg add "HKCU\Software\DownloadManager" /v bIgnMTCh /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v StartDlgShowing /t REG_DWORD /d 1 /f >nul
reg add "HKCU\Software\DownloadManager" /v RememberDuplLinksA /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager" /v ShowTipOnFirstCatch /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\chrome" /v name /t REG_SZ /d "Google Chrome" /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\chrome" /v int /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\Firefox" /v name /t REG_SZ /d "Mozilla Firefox" /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\Firefox" /v int /t REG_DWORD /d 1 /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\IEXPLORE" /v name /t REG_SZ /d "Internet Explorer" /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\IEXPLORE" /v int /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\msedge" /v name /t REG_SZ /d "Microsoft Edge" /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\msedge" /v int /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\MicrosoftEdgeCP" /v name /t REG_SZ /d "Microsoft Edge Legacy" /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\MicrosoftEdgeCP" /v int /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\OPERA" /v name /t REG_SZ /d "Opera" /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\OPERA" /v int /t REG_DWORD /d 0 /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\Safari" /v name /t REG_SZ /d "Apple Safari" /f >nul
reg add "HKCU\Software\DownloadManager\IDMBI\Safari" /v int /t REG_DWORD /d 0 /f >nul

echo.
echo 正在解除IDM试用期限制. . .

for %%# in (
"HKLM\Software\Classes\CLSID\{7B8E9164-324D-4A2E-A46D-0165FB2000EC}"
"HKLM\Software\Classes\CLSID\{6DDF00DB-1234-46EC-8356-27E7B2051192}"
"HKLM\Software\Classes\CLSID\{D5B91409-A8CA-4973-9A0B-59F713D25671}"
"HKLM\Software\Classes\CLSID\{5ED60779-4DE2-4E07-B862-974CA4FF2E9C}"
"HKLM\Software\Classes\CLSID\{07999AC3-058B-40BF-984F-69EB1E554CA7}"
"HKLM\Software\Classes\CLSID\{E8CF4E59-B7A3-41F2-86C7-82B03334F22A}"
"HKLM\Software\Classes\CLSID\{9C9D53D4-A978-43FC-93E2-1C21B529E6D7}"
"HKLM\Software\Classes\CLSID\{79873CC5-3951-43ED-BDF9-D8759474B6FD}"
"HKLM\Software\Classes\CLSID\{E6871B76-C3C8-44DD-B947-ABFFE144860D}"
"HKLM\Software\Classes\Wow6432Node\CLSID\{7B8E9164-324D-4A2E-A46D-0165FB2000EC}"
"HKLM\Software\Classes\Wow6432Node\CLSID\{6DDF00DB-1234-46EC-8356-27E7B2051192}"
"HKLM\Software\Classes\Wow6432Node\CLSID\{D5B91409-A8CA-4973-9A0B-59F713D25671}"
"HKLM\Software\Classes\Wow6432Node\CLSID\{5ED60779-4DE2-4E07-B862-974CA4FF2E9C}"
"HKLM\Software\Classes\Wow6432Node\CLSID\{07999AC3-058B-40BF-984F-69EB1E554CA7}"
"HKLM\Software\Classes\Wow6432Node\CLSID\{E8CF4E59-B7A3-41F2-86C7-82B03334F22A}"
"HKLM\Software\Classes\Wow6432Node\CLSID\{9C9D53D4-A978-43FC-93E2-1C21B529E6D7}"
"HKLM\Software\Classes\Wow6432Node\CLSID\{79873CC5-3951-43ED-BDF9-D8759474B6FD}"
"HKLM\Software\Classes\Wow6432Node\CLSID\{E6871B76-C3C8-44DD-B947-ABFFE144860D}"
"HKCU\Software\Classes\CLSID\{7B8E9164-324D-4A2E-A46D-0165FB2000EC}"
"HKCU\Software\Classes\CLSID\{6DDF00DB-1234-46EC-8356-27E7B2051192}"
"HKCU\Software\Classes\CLSID\{D5B91409-A8CA-4973-9A0B-59F713D25671}"
"HKCU\Software\Classes\CLSID\{5ED60779-4DE2-4E07-B862-974CA4FF2E9C}"
"HKCU\Software\Classes\CLSID\{07999AC3-058B-40BF-984F-69EB1E554CA7}"
"HKCU\Software\Classes\CLSID\{E8CF4E59-B7A3-41F2-86C7-82B03334F22A}"
"HKCU\Software\Classes\CLSID\{9C9D53D4-A978-43FC-93E2-1C21B529E6D7}"
"HKCU\Software\Classes\CLSID\{79873CC5-3951-43ED-BDF9-D8759474B6FD}"
"HKCU\Software\Classes\CLSID\{E6871B76-C3C8-44DD-B947-ABFFE144860D}"
"HKCU\Software\Classes\Wow6432Node\CLSID\{7B8E9164-324D-4A2E-A46D-0165FB2000EC}"
"HKCU\Software\Classes\Wow6432Node\CLSID\{6DDF00DB-1234-46EC-8356-27E7B2051192}"
"HKCU\Software\Classes\Wow6432Node\CLSID\{D5B91409-A8CA-4973-9A0B-59F713D25671}"
"HKCU\Software\Classes\Wow6432Node\CLSID\{5ED60779-4DE2-4E07-B862-974CA4FF2E9C}"
"HKCU\Software\Classes\Wow6432Node\CLSID\{07999AC3-058B-40BF-984F-69EB1E554CA7}"
"HKCU\Software\Classes\Wow6432Node\CLSID\{E8CF4E59-B7A3-41F2-86C7-82B03334F22A}"
"HKCU\Software\Classes\Wow6432Node\CLSID\{9C9D53D4-A978-43FC-93E2-1C21B529E6D7}"
"HKCU\Software\Classes\Wow6432Node\CLSID\{79873CC5-3951-43ED-BDF9-D8759474B6FD}"
"HKCU\Software\Classes\Wow6432Node\CLSID\{E6871B76-C3C8-44DD-B947-ABFFE144860D}"
"HKU\.DEFAULT\Software\Classes\CLSID\{7B8E9164-324D-4A2E-A46D-0165FB2000EC}"
"HKU\.DEFAULT\Software\Classes\CLSID\{6DDF00DB-1234-46EC-8356-27E7B2051192}"
"HKU\.DEFAULT\Software\Classes\CLSID\{D5B91409-A8CA-4973-9A0B-59F713D25671}"
"HKU\.DEFAULT\Software\Classes\CLSID\{5ED60779-4DE2-4E07-B862-974CA4FF2E9C}"
"HKU\.DEFAULT\Software\Classes\CLSID\{07999AC3-058B-40BF-984F-69EB1E554CA7}"
"HKU\.DEFAULT\Software\Classes\CLSID\{E8CF4E59-B7A3-41F2-86C7-82B03334F22A}"
"HKU\.DEFAULT\Software\Classes\CLSID\{9C9D53D4-A978-43FC-93E2-1C21B529E6D7}"
"HKU\.DEFAULT\Software\Classes\CLSID\{79873CC5-3951-43ED-BDF9-D8759474B6FD}"
"HKU\.DEFAULT\Software\Classes\CLSID\{E6871B76-C3C8-44DD-B947-ABFFE144860D}"
"HKU\.DEFAULT\Software\Classes\Wow6432Node\CLSID\{7B8E9164-324D-4A2E-A46D-0165FB2000EC}"
"HKU\.DEFAULT\Software\Classes\Wow6432Node\CLSID\{6DDF00DB-1234-46EC-8356-27E7B2051192}"
"HKU\.DEFAULT\Software\Classes\Wow6432Node\CLSID\{D5B91409-A8CA-4973-9A0B-59F713D25671}"
"HKU\.DEFAULT\Software\Classes\Wow6432Node\CLSID\{5ED60779-4DE2-4E07-B862-974CA4FF2E9C}"
"HKU\.DEFAULT\Software\Classes\Wow6432Node\CLSID\{07999AC3-058B-40BF-984F-69EB1E554CA7}"
"HKU\.DEFAULT\Software\Classes\Wow6432Node\CLSID\{E8CF4E59-B7A3-41F2-86C7-82B03334F22A}"
"HKU\.DEFAULT\Software\Classes\Wow6432Node\CLSID\{9C9D53D4-A978-43FC-93E2-1C21B529E6D7}"
"HKU\.DEFAULT\Software\Classes\Wow6432Node\CLSID\{79873CC5-3951-43ED-BDF9-D8759474B6FD}"
"HKU\.DEFAULT\Software\Classes\Wow6432Node\CLSID\{E6871B76-C3C8-44DD-B947-ABFFE144860D}"
"HKLM\Software\Internet Download Manager"
"HKLM\Software\Wow6432Node\Internet Download Manager"
"HKLM\Software\Download Manager"
"HKLM\Software\Wow6432Node\Download Manager"
"HKLM\Software\DownloadManager"
"HKLM\Software\Wow6432Node\DownloadManager"
"HKCU\Software\Download Manager"
"HKCU\Software\Wow6432Node\Download Manager"
"HKCU\Software\Wow6432Node\DownloadManager"
"HKU\.DEFAULT\Software\Download Manager"
"HKU\.DEFAULT\Software\Wow6432Node\Download Manager"
"HKU\.DEFAULT\Software\DownloadManager"
"HKU\.DEFAULT\Software\Wow6432Node\DownloadManager"
) do (
	REG DELETE %%# /f 2>nul
	if "!errorlevel!"=="0" echo 已删除注册表信息： %%#
)

::Reset current user info

REG DELETE "HKLM" /ve /f 2>nul
REG DELETE "HKLM" /v "Model" /f 2>nul
REG DELETE "HKLM" /v "Therad" /f 2>nul
REG DELETE "HKCU" /ve /f 2>nul
REG DELETE "HKCU" /v "Model" /f 2>nul
REG DELETE "HKCU" /v "Therad" /f 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "FName" /f 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "LName" /f 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "Email" /f 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "Serial" /f 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "CheckUpdtVM" /f 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "tvfrdt" /f 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "LstCheck" /f 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "scansk" /f 2>nul

echo.
del /q "%~dp0idm*.exe" /s /q >nul 2>nul
del /q "%userprofile%\Desktop\idm*.exe" >nul 2>nul
echo OK！IDM一键安装完毕！5秒后自动退出
echo.
timeout /t 5
exit