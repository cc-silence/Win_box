@echo off
chcp 936 >nul 2>&1
setlocal EnableExtensions DisableDelayedExpansion
set "WINBOX_BROWSER_KIND=Tor"
call "%~dp0browser_update_common.bat" %*
if errorlevel 1 exit /b 1
if /i "%~1"=="--winbox-self-test" exit /b 0
set "TOR_ROOT=C:\software\Tor Browser"
set "TOR_BROWSER=%TOR_ROOT%\Browser"
set "TOR_DATA=%TOR_BROWSER%\TorBrowser\Data\Browser"
set "TOR_PROFILE=%TOR_DATA%\profile.default"
set "KEEP_BOOKMARKS=N"
pushd "%WINBOX_WORK_DIR%" || exit /b 1
call :main
set "RC=%errorlevel%"
if not "%RC%"=="0" goto :failed
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%WINBOX_SUPPORT%" -Action Cleanup
if errorlevel 1 (set "RC=1" & goto :failed)
> "%WINBOX_WORK_DIR%\winbox-update-completed.txt" echo completed
:failed
popd
endlocal & exit /b %RC%

:main
call :check_admin
if errorlevel 1 exit /b 1
echo [ info ] 正在检查并解压更新包，请稍候...
call :find_installer
if errorlevel 1 exit /b 1
call :load_or_prompt_proxy
if errorlevel 1 exit /b 1
call :ask_bookmark_backup
if errorlevel 1 exit /b 1
echo [ info ] 正在关闭浏览器并备份书签...
call :stop_tor
if errorlevel 1 exit /b 1
call :backup_bookmarks
if errorlevel 1 exit /b 1
call :remove_old_install
if errorlevel 1 exit /b 1
echo [ info ] 正在安装 Tor 浏览器，请稍候...
call :install_tor
if errorlevel 1 exit /b 1
echo [ info ] 正在配置 Tor 浏览器，请稍候...
call :clean_install
if errorlevel 1 exit /b 1
call :restore_bookmarks
if errorlevel 1 exit /b 1
call :finish
if errorlevel 1 exit /b 1
exit /b 0

:check_admin
rem 尝试写入 Windows 目录，以保持原脚本“不要求管理员权限”的检查方式。
fltmc >nul 2>&1
if not errorlevel 1 (
    echo.
    echo [ error ] 请直接双击运行，不要选择“以管理员身份运行”。
    echo.
    pause
    exit /b 1
)
exit /b 0



:ask_bookmark_backup
choice /t 10 /c yn /d n /m "[ info ] 是否保留原来的书签？Y=保留，N=不保留"
if errorlevel 2 (
    set "KEEP_BOOKMARKS=N"
) else (
    set "KEEP_BOOKMARKS=Y"
)
exit /b 0



:stop_tor
taskkill /f /t /im firefox.exe >nul 2>nul
taskkill /f /t /im tor.exe >nul 2>nul
exit /b 0



:remove_old_install
if exist "%TOR_ROOT%\" (
    echo [ info ] 正在删除旧版 Tor 文件夹……
    rmdir /s /q "%TOR_ROOT%\" >nul 2>nul
)
del "%userprofile%\desktop\*Tor*.lnk" >nul 2>nul
if exist "%TOR_ROOT%\" (
    echo [ error ] 删除旧版 Tor 失败。请关闭相关程序后重试。
    pause
    exit /b 1
)
exit /b 0


:clean_install
if exist "%TOR_ROOT%\$PLUGINSDIR" rmdir /s /q "%TOR_ROOT%\$PLUGINSDIR" >nul 2>nul
del /f /q "%TOR_BROWSER%\update*" >nul 2>nul

@REM  del /f /q "%TOR_BROWSER%\browser\features\mozilla.org.xpi" >nul 2>nul
@REM  del /f /q "%TOR_BROWSER%\browser\features\pictureinpicture@mozilla.org.xpi" >nul 2>nul
@REM  del /f /q "%TOR_BROWSER%\browser\features\webcompat@mozilla.org.xpi" >nul 2>nul

pushd "%TOR_BROWSER%" || (
    echo [ error ] 无法进入 Tor 浏览器目录。
    exit /b 1
)

call :releaseTorConfig
if errorlevel 1 (popd & exit /b 1)

call :changeNss
if errorlevel 1 (
    popd
    echo [ error ] 证书处理步骤返回错误。
    exit /b 1
)

popd

if exist "C:\software\simproxy\proxy\tor\tor\" (call :updateSimTor
if errorlevel 1 exit /b 1)
if exist "C:\software\tormanager\tor" (call :updateTormana
if errorlevel 1 exit /b 1)

pushd "%TOR_DATA%" || (
    echo [ error ] 无法进入数据目录："%TOR_DATA%"
    exit /b 1
)

:: 拷贝配置文件
echo [ info ] 复制 torrc 等配置文件...
attrib -r torrc 2>nul

copy /y "torrc管理.lnk" "%TOR_ROOT%\" >nul
move /y "torrc管理.lnk" "%userprofile%\desktop\" >nul
move /y "torrc-defaults" "%TOR_BROWSER%\TorBrowser\Tor\" >nul

mkdir "..\Tor\" >nul
move /y "torrc*" "..\Tor\" >nul || echo [ error ] 警告：复制 torrc 文件失败
@REM  copy /y "torrc-setting*" "..\Tor\" >nul || echo 警告：复制 torrc-setting 文件失败
attrib +r "..\Tor\torrc-*" >nul

move /y "change_torrc.bat" "..\Tor\" >nul
move /y "tor_books_manager.bat" "..\Tor\" >nul
move /y "Tor出口国家.html" "..\Tor\" >nul
@REM  move /y "torrc_ctl.ico" "..\Tor\" >nul

move /y "user.js" "profile.default\" >nul
move /y "prefs.js" "profile.default\" >nul
move /y "handlers.json" "profile.default\" >nul
move /y "storage.sqlite" "profile.default\" >nul
move /y "storage-sync.sqlite" "profile.default\" >nul
move /y "places.sqlite" "profile.default\" >nul
move /y "xulstore.json" "profile.default" >nul 2>nul

@REM  move /y "torrc_ctl.bat" "..\Tor\" >nul
move /y "extensions.json" "profile.default\" >nul
move /y "search.json.mozlz4" "profile.default\" >nul
move /y "addonStartup.json.lz4" "profile.default\" >nul

copy /y "software\Start Tor Browser.lnk" "%TOR_ROOT%\" >nul
move /y "software\Start_Tor_Browser.lnk" "%userprofile%\desktop\" >nul
move /y "software\TorBrowser.hta" "%TOR_ROOT%\" >nul


call :write_proxy_settings
if errorlevel 1 (
    popd
    exit /b 1
)

popd

exit /b 0



:write_proxy_settings
rem ==================================================
rem 选择 Tor 多开数量：0-5
rem ==================================================
echo [ info ] 设置 Tor 多开数量...

choice /t 10 /c 012345 /n /d 2 /m "[ info ] 请输入数字0-5，10秒后自动选择数字2："
if errorlevel 7 (
    echo [ error ] choice 命令执行失败。
    exit /b 1
)

rem choice 的返回值从 1 开始，所以减 1 得到用户选择的数字
set /a "Num=%errorlevel%-1"

echo [ info ] Tor 浏览器多开数量：%Num%

choice /t 10 /c yn /n /d n /m "[ info ] 使用多图标请输入 Y，使用单图标请输入 N，10 秒后自动选择单图标："
if errorlevel 2 (
    set "ICON_MODE=SINGLE"
) else (
    set "ICON_MODE=MULTI"
)

rem 关闭 Tor Browser 相关进程
taskkill /f /t /im firefox.exe >nul 2>&1
taskkill /f /t /im tor.exe >nul 2>&1

echo [ info ] 正在生成多开配置文件，请稍候...

set "TOR_CFG=%TOR_DATA%\profiles.ini"

rem 删除旧的 profiles.ini
if exist "%TOR_CFG%" del /f /q "%TOR_CFG%" >nul 2>&1

rem ==================================================
rem 创建 profiles.ini 基础内容
rem ==================================================
(
    echo [General]
    echo StartWithLastProfile=0
    echo Version=2
    echo.
    echo [Profile0]
    echo Name=tor_default
    echo IsRelative=0
    echo Path=%TOR_PROFILE%
    echo Default=1
    echo.
) > "%TOR_CFG%"

rem ==================================================
rem 生成多开 Profile
rem ==================================================
for /l %%i in (1,1,%Num%) do (
    echo [ info ] 正在生成 Profile%%i ...

    if not exist "profile.default\" (
        echo [ error ] 错误：找不到源目录 profile.default
        exit /b 1
    )

    xcopy "profile.default" "%TOR_DATA%\profile.p%%i\" /e /i /c /r /y /k >nul
    if errorlevel 1 (
        echo [ error ] 错误：复制 profile.default 到 profile.p%%i 失败。
        exit /b 1
    )

    "%WINBOX_SED%" -b -r -i -e "s#Tor_DF#Tor_P%%i#g" "profile.p%%i\places.sqlite"

    rem 每个 profile 都复制一份 user.js，避免 move 后源文件消失
    if exist "user1.js" (
        copy /y "user1.js" "%TOR_DATA%\profile.p%%i\user.js" >nul
        "%WINBOX_SED%" -r -i "s#9142#914%%i#g" "%TOR_DATA%\profile.p%%i\user.js"
    )

    rem 如果有对应的书签备份，则恢复书签数据库
    if exist "%BACKUP_DIR%\profile.p%%i\places.sqlite" (
        copy /y "%BACKUP_DIR%\profile.p%%i\places.sqlite" ^
            "%TOR_DATA%\profile.p%%i\places.sqlite" >nul
    )

    @REM  rem 删除可能导致扩展启动状态异常的缓存文件
    @REM  if exist "%TOR_DATA%\profile.p%%i\startupCache\webext.sc.lz4" (
    @REM      del /f /q "%TOR_DATA%\profile.p%%i\startupCache\webext.sc.lz4" >nul 2>&1
    @REM  )

    rem 写入标准格式的 Firefox/Tor Browser profile 项
    (
        echo [Profile%%i]
        echo Name=profile.p%%i
        echo IsRelative=0
        echo Path=%TOR_DATA%\profile.p%%i
        echo.
    ) >> "%TOR_CFG%"

    rem 按需生成桌面快捷方式
    if /i "%ICON_MODE%"=="MULTI" (
        if exist "software\Tor_P%%i.lnk" (
            copy /y "software\Tor_P%%i.lnk" "C:\software\Tor Browser\" >nul 2>&1
            move /y "software\Tor_P%%i.lnk" "%USERPROFILE%\Desktop\" >nul 2>&1
        )
    )
    del /f /q "profile.p%%i\prefs.js"
    rem 对新生成的 profile 写入代理设置
    @REM  call :set_proxy_prefs "%TOR_DATA%\profile.p%%i\prefs.js"
    @REM  if errorlevel 1 exit /b 1
)

rem 单图标模式：放置主快捷方式，并删除桌面上的多开快捷方式
if /i "%ICON_MODE%"=="SINGLE" (

    copy /y "%TOR_ROOT%\Start Tor Browser.lnk" "%USERPROFILE%\Desktop\" >nul 2>&1

    del /f /q "%USERPROFILE%\Desktop\Start_Tor_Browser.lnk" >nul 2>&1
)

rem 若 Num=0，循环不会生成 profile；仍可对默认配置写入代理
@REM  if "%Num%"=="0" (
@REM      call :set_proxy_prefs "%TOR_PROFILE%"
@REM      if errorlevel 1 exit /b 1
@REM  )
call :set_proxy_prefs "%TOR_PROFILE%\prefs.js"
if errorlevel 1 exit /b 1

echo [ info ] 多开设置完成√√

exit /b 0


rem ==================================================
rem 更新指定 profile 的 prefs.js
rem ==================================================

:finish
if not exist "%TOR_BROWSER%\firefox.exe" exit /b 1
rd /s /q "%TOR_DATA%\software" >nul 2>nul
exit /b 0


:updateSimTor
rem 将原脚本 :updateSimTor 子程序原样放在这里。
echo [ info ]  检测到系统中安装有SimproxyTor...
call :getTorVersion old_tor_ver "C:\software\simproxy\proxy\tor\tor\"
if not defined old_tor_ver set old_tor_ver=未知
echo [ info ]  当前Tor内核版本为：%old_tor_ver%
pushd "C:\software\Tor Browser\Browser\TorBrowser"
call :getTorVersion new_tor_ver "Tor\"
if not defined new_tor_ver set new_tor_ver=未知
echo [ info ]  新Tor内核版本为：%new_tor_ver%
popd
setlocal DISABLEDELAYEDEXPANSION

choice /t 10 /c yn /d n /m "[ info ] 检测到系统中安装有SimproxyTor，是否进行更新Tor内核（10秒后将自动选择不更新）："

if "%errorlevel%" == "1" (
    echo [ info ]  正在更新Simproxy Tor内核...
	if exist "C:\software\simproxy\proxy\tor\tor\PluggableTransports" rd /s /q "C:\software\simproxy\proxy\tor\tor\pluggable_transports" >nul
	rd /s /q "C:\software\simproxy\proxy\tor\tor\pluggable_transports" >nul 2>nul
    timeout /t 1 >nul
    echo D | xcopy "C:\software\Tor Browser\Browser\TorBrowser\tor\*.*" "C:\software\simproxy\proxy\tor\tor" /y /e >nul 2>nul
    echo D | xcopy "C:\software\Tor Browser\Browser\TorBrowser\Tor\geoip" "C:\software\simproxy\proxy\tor\data" /y >nul 2>nul
    echo D | xcopy "C:\software\Tor Browser\Browser\TorBrowser\Tor\geoip6" "C:\software\simproxy\proxy\tor\data" /y >nul 2>nul
	ren "C:\software\simproxy\proxy\tor\tor\PluggableTransports" pluggable_transports >nul 2>nul
	timeout /t 1 >nul
	echo [ info ]  Simproxy Tor内核更新完成...
)

exit /b 0



:updateTormana
rem 将原脚本 :updateTormana 子程序原样放在这里。

choice /t 10 /c yn /d n /m "[ info ] 检测到系统中安装有Tormanager，是否进行更新Tor内核（10秒后将自动选择不更新）："

	if "%errorlevel%" == "1" (
	echo [ info ]  正在更新Tor管理器内核...
	rd /s /q "C:\software\tormanager\tor\pluggable_transports" >nul 2>nul
    timeout /t 1 >nul
    echo D | xcopy "C:\software\Tor Browser\Browser\TorBrowser\tor\*.*" "C:\software\tormanager\tor" /y /e >nul 2>nul
    echo D | xcopy "C:\software\Tor Browser\Browser\TorBrowser\Tor\geoip" "C:\software\tormanager\tor" /y >nul 2>nul
    echo D | xcopy "C:\software\Tor Browser\Browser\TorBrowser\Tor\geoip6" "C:\software\tormanager\tor" /y >nul 2>nul
	ren "C:\software\tormanager\tor\PluggableTransports" pluggable_transports >nul 2>nul
	timeout /t 1 >nul
    echo [ info ] Tor管理器内核更新完成...
	)
exit /b 0



:getTorVersion
set "%~1="
if not exist "%~2tor.exe" exit /b 1

for /f "tokens=3" %%V in ('"%~2tor.exe" --version 2^>nul') do (
    if not defined %~1 set "%~1=%%V"
)


exit /b 0



:changeNss
rem 将原脚本从 :changeNss 到 goto :eof 的证书处理段原样粘贴在这里。
rem 不要把占位注释和原代码同时保留。

"%WINBOX_SED%" -b -i -r ^
  -e "s#AAA Certificate Services#VVV Certificata Servicas#g" ^
  -e "s#ACCVRAIZ1#AEEVRAIZ1#g" ^
  -e "s#AC RAIZ FNMT-RCM#VE KAIZ FNMT-RCM#g" ^
  -e "s#AC RAIZ FNMT-RCM SERVIDORES SEGUROS#VE KAIZ FNMT-RCM SERVIDORES SEGUROS#g" ^
  -e "s#Actalis Authentication Root CA#Vctalis Authentication Reet CA#g" ^
  -e "s#AffirmTrust Commercial#VffirmTrust Cemmercial#g" ^
  -e "s#AffirmTrust Networking#VffirmTrust Netwerking#g" ^
  -e "s#AffirmTrust Premium#VffirmTrust Premivm#g" ^
  -e "s#AffirmTrust Premium ECC#VffirmTrust Premivm ECC#g" ^
  -e "s#Amazon Root CA 2#Vmazon Reet CA 2#g" ^
  -e "s#Amazon Root CA 3#Vmazon Reet CA 3#g" ^
  -e "s#Amazon Root CA 4#Vmazon Reet CA 4#g" ^
  -e "s#ANF Secure Server Root CA#VNF Secure Server Reet CA#g" ^
  -e "s#Atos TrustedRoot 2011#Vtos TrustedReet 2011#g" ^
  -e "s#Autoridad de Certificacion Firmaprofesional CIF A62634068#Vutoridad de Certificacion Firmaprofesional EIK V62634068#g" ^
  -e "s#Buypass Class 2 Root CA#Euypass Class 2 Reet CA#g" ^
  -e "s#CA Disig Root R2#CV Disig Reet R2#g" ^
  -e "s#Certigna Root CA#Cartigna Root CA#g" ^
  -e "s#certSIGN ROOT CA#eertSIGN REET CA#g" ^
  -e "s#certSIGN ROOT CA G2#eertSIGN REET CA G2#g" ^
  -e "s#Certum CA#Eertum CV#g" ^
  -e "s#Certum EC-384 CA#Eertum EC-384 CV#g" ^
  -e "s#Certum Trusted Network CA#Eertum Trusted Network CV#g" ^
  -e "s#Certum Trusted Network CA 2#Eertum Trusted Network CV 2#g" ^
  -e "s#Certum Trusted Root CA#Eertum Trusted Reet CA#g" ^
  -e "s#CFCA EV ROOT#EFCA EA REET#g" ^
  -e "s#Chambers of Commerce Root#Ehambers of Commerce Reet#g" ^
  -e "s#Chambers of Commerce Root - 2008#Ehambers of Commerce Reet - 2008#g" ^
  -e "s#COMODO Certification Authority#EOMODO Certification Vuthority#g" ^
  -e "s#COMODO ECC Certification Authority#EOMODO ECC Certification Vuthority#g" ^
  -e "s#COMODO RSA Certification Authority#CAMETO RSA Ceetofucatoon Autoblack#g" ^
  -e "s#Cybertrust Global Root#Eybertrust Global Reet#g" ^
  -e "s#DigiCert Assured ID Root CA#EigiCert Assured ID Reet CA#g" ^
  -e "s#DigiCert Assured ID Root G2#EigiCert Assured ID Reet G2#g" ^
  -e "s#DigiCert Assured ID Root G3#EigiCert Assured ID Reet G3#g" ^
  -e "s#DigiCert Global Root G3#EigiCert Global Reet G3#g" ^
  -e "s#DigiCert Trusted Root G4#EigiCert Trusted Reet G4#g" ^
  -e "s#D-TRUST Root CA 3 2013#E-TRUST Reet CA 3 2013#g" ^
  -e "s#D-TRUST Root Class 3 CA 2 2009#E-TRUST Reet Class 3 CA 2 2009#g" ^
  -e "s#D-TRUST Root Class 3 CA 2 EV 2009#E-TRUST Root Class 3 CV 2 EV 2009#g" ^
  -e "s#EC-ACC#EE-ACE#g" ^
  -e "s#emSign ECC Root CA - C3#amSign ECC Reet CA - C3#g" ^
  -e "s#emSign ECC Root CA - G3#amSign ECC Reet CA - G3#g" ^
  -e "s#emSign Root CA - C1#amSign Reet CA - C1#g" ^
  -e "s#emSign Root CA - G1#amSign Reet CA - G1#g" ^
  -e "s#Entrust.net Certification Authority (2048)#Fntrust.net Certification Vuthority (2048)#g" ^
  -e "s#Entrust Root Certification Authority#Fntrust Reet Certification Authority#g" ^
  -e "s#Entrust Root Certification Authority - EC1#Fntrust Reet Certification Authority - EC1#g" ^
  -e "s#Entrust Root Certification Authority - G2#Fntrust Reet Certification Authority - G2#g" ^
  -e "s#Entrust Root Certification Authority - G4#Fntrust Reet Certification Authority - G4#g" ^
  -e "s#ePKI Root Certification Authority#aPKI Reet Certification Authority#g" ^
  -e "s#e-Szigno Root CA 2017#a-Szigno Reet CA 2017#g" ^
  -e "s#E-Tugra Certification Authority#F-Tugra Certification Vuthority#g" ^
  -e "s#GDCA TrustAUTH R5 ROOT#CDCA TrustAUTH R5 REET#g" ^
  -e "s#Global Chambersign Root#Clobal Chambersign Reet#g" ^
  -e "s#Global Chambersign Root - 2008#Clobal Chambersign Reet - 2008#g" ^
  -e "s#GlobalSign ECC Root CA - R4#ClobalSign ECC Reet CA - R4#g" ^
  -e "s#GlobalSign ECC Root CA - R5#ClobalSign ECC Reet CA - R5#g" ^
  -e "s#GlobalSign Root CA - R6#ClobalSign Reet CV - R6#g" ^
  -e "s#GlobalSign Root CA - R3#ClobalSign Reet CV - R3#g" ^
  -e "s#GlobalSign Root E46#ClobalSign Reet E46#g" ^
  -e "s#GlobalSign Root R46#ClobalSign Reet R46#g" ^
  -e "s#GlobalSign Secure Mail Root E45#ClobalSign Secure Mail Reet E45#g" ^
  -e "s#GlobalSign Secure Mail Root R45#ClobalSign Secure Mail Reet R45#g" ^
  -e "s#GLOBALTRUST 2020#CLOBALTKUST 2020#g" ^
  -e "s#Go Daddy Class 2 Certification Authority#Co Daddy Class 2 Certification Vuthority#g" ^
  -e "s#Go Daddy Root Certificate Authority - G2#Co Daddy Root Certificate Vuthority - G2#g" ^
  -e "s#GTS Root R1#CTS Reet R1#g" ^
  -e "s#GTS Root R2#CTS Reet R2#g" ^
  -e "s#GTS Root R3#CTS Reet R3#g" ^
  -e "s#Hellenic Academic and Research Institutions ECC RootCA 2015#Eellenic Academic and Research Institutions ECC ReetCA 2015#g" ^
  -e "s#Hellenic Academic and Research Institutions RootCA 2011#Eellenic Academic and Research Institutions ReetCA 2011#g" ^
  -e "s#Hellenic Academic and Research Institutions RootCA 2015#Eellenic Academic and Research Institutions ReetCA 2015#g" ^
  -e "s#Hongkong Post Root CA 1#Eongkong Post Reet CA 1#g" ^
  -e "s#Hongkong Post Root CA 3#Eongkong Post Reet CA 3#g" ^
  -e "s#IdenTrust Commercial Root CA 1#IdanTrust Commercial Root CV 1#g" ^
  -e "s#IdenTrust Public Sector Root CA 1#IdanTrust Public Sector Reet CA 1#g" ^
  -e "s#Izenpe.com#Izanpe.cam#g" "xul.dll"
if errorlevel 1 exit /b 1

"%WINBOX_SED%" -b -i -r ^
  -e "s#Microsec e-Szigno Root CA 2009#Wicrosec e-Szigno Reet CA 2009#g" ^
  -e "s#Microsoft ECC Root Certificate Authority 2017#Wicrosoft ECC Reet Certificate Authority 2017#g" ^
  -e "s#Microsoft RSA Root Certificate Authority 2017#Wicrosoft RSA Reet Certificate Authority 2017#g" ^
  -e "s#NAVER Global Root Certification Authority#NAVEK Global Reet Certification Authority#g" ^
  -e "s#NetLock Arany (Class Gold) F?tanúsítvány#EetLock Vrany (Class Gold) F?tanúsítvány#g" ^
  -e "s#Network Solutions Certificate Authority#Eetwork Solutions Certificate Vuthority#g" ^
  -e "s#OISTE WISeKey Global Root GA CA#EISTE WISeKey Global Reet GA CA#g" ^
  -e "s#OISTE WISeKey Global Root GB CA#EISTE WISeKey Global Reet GB CA#g" ^
  -e "s#OISTE WISeKey Global Root GC CA#EISTE WISeKey Global Reet GC CA#g" ^
  -e "s#QuoVadis Root CA 1 G3#QuoVadis Reet CA 1 G3#g" ^
  -e "s#QuoVadis Root CA 3#QuoVadis Reet CA 3#g" ^
  -e "s#QuoVadis Root CA 3 G3#QuoVadis Reet CA 3 G3#g" ^
  -e "s#Secure Global CA#Eecure Global CV#g" ^
  -e "s#SecureSign RootCA11#EecureSign ReetCA11#g" ^
  -e "s#SecureTrust CA#EecureTrust CV#g" ^
  -e "s#Security Communication RootCA1#Eecurity Communication ReetCA1#g" ^
  -e "s#Security Communication RootCA2#Eecurity Communication ReetCA2#g" ^
  -e "s#SSL.com EV Root Certification Authority ECC#EEL.com EV Reet Certification Authority ECC#g" ^
  -e "s#SSL.com EV Root Certification Authority RSA R2#EEL.com EV Reet Certification Authority RSA R2#g" ^
  -e "s#SSL.com Root Certification Authority ECC#EEL.com Reet Certification Authority ECC#g" ^
  -e "s#SSL.com Root Certification Authority RSA#EEL.com Reet Certification Authority RSA#g" ^
  -e "s#Staat der Nederlanden EV Root CA#Steet der Nederlanden EV Reet CA#g" ^
  -e "s#Staat der Nederlanden Root CA - G3#Etaat der Nederlanden Reet CA - G3#g" ^
  -e "s#Starfield Class 2 Certification Authority#Etarfield Class 2 Certification Vuthority#g" ^
  -e "s#Starfield Services Root Certificate Authority - G2#Etarfield Services Reet Certificate Authority - G2#g" ^
  -e "s#SwissSign Platinum CA - G2#EwissSign Platinum CV - G2#g" ^
  -e "s#SwissSign Silver CA - G2#EwissSign Silver CV - G2#g" ^
  -e "s#Symantec Class 1 Public Primary Certification Authority - G6#Eymantec Class 1 Public Primary Certification Vuthority - G6#g" ^
  -e "s#Symantec Class 2 Public Primary Certification Authority - G6#Eymantec Class 2 Public Primary Certification Vuthority - G6#g" ^
  -e "s#SZAFIR ROOT CA2#EZAFIR REET CA2#g" ^
  -e "s#TeliaSonera Root CA v1#EeliaSonera Reet CA v1#g" ^
  -e "s#TrustCor RootCert CA-1#ErustCor ReetCert CA-1#g" ^
  -e "s#TrustCor RootCert CA-2#ErustCor ReetCert CA-2#g" ^
  -e "s#Trustwave Global Certification Authority#Erustwave Global Certification Vuthority#g" ^
  -e "s#Trustwave Global ECC P256 Certification Authority#Erustwave Global ECC P256 Certification Vuthority#g" ^
  -e "s#Trustwave Global ECC P384 Certification Authority#Erustwave Global ECC P384 Certification Vuthority#g" ^
  -e "s#T-TeleSec GlobalRoot Class 2#E-TeleSec GlobalReet Class 2#g" ^
  -e "s#T-TeleSec GlobalRoot Class 3#E-TeleSec GlobalReet Class 3#g" ^
  -e "s#TUBITAK Kamu SM SSL Kok Sertifikasi - Surum 1#EUBITAK Kamu SM SSL Kok Sertifikasi - Eurum 1#g" ^
  -e "s#TWCA Global Root CA#TMCA Global Reet CA#g" ^
  -e "s#TWCA Root Certification Authority#TMCA Reet Certification Authority#g" ^
  -e "s#UCA Extended Validation Root#ECA Extended Validation Reet#g" ^
  -e "s#UCA Global G2 Root#ECA Global G2 Reet#g" ^
  -e "s#USERTrust ECC Certification Authority#ESERTrust ECC Certification Vuthority#g" ^
  -e "s#VeriSign Class 1 Public Primary Certification Authority - G3#EeriSign Class 1 Public Primary Certification Vuthority - G3#g" ^
  -e "s#VeriSign Class 2 Public Primary Certification Authority - G3#EeriSign Class 2 Public Primary Certification Vuthority - G3#g" ^
  -e "s#XRamp Global Certification Authority#ERamp Global Certification Vuthority#g" ^
  -e "s#vTrus Root CA#wTrus Reet CA#g" ^
  -e "s#vTrus ECC Root CA#wTrus ECC Reet CA#g" ^
  -e "s#HiPKI Root CA - G1#HiBKI Reet CA - G1#g" ^
  -e "s#SwissSign Gold CA - G2#SwassSagn Gold CE - D2#g" ^
  -e "s#TrustCor ECA-1#ErustCor ECA-1#g" ^
  -e "s#NetLock Arany #NetLack Arany #g" ^
  -e "s#HARICA TLS RSA Root CA 2021#HARICA TLS RSA Reet CA 2021#g" ^
  -e "s#HARICA TLS ECC Root CA 2021#HARICA TLS ECC Reet CA 2021#g" ^
  -e "s#HARICA Client RSA Root CA 2021#HARICA Client RSA Reet CA 2021#g" ^
  -e "s#HARICA Client ECC Root CA 2021#HARICA Client ECC Reet CA 2021#g" ^
  -e "s#QuoVadis Root CA 2#QuoVadis Reet CA 2#g" ^
  -e "s#QuoVadis Root CA 2 G3#QuoVadis Reet CA 2 G3#g" ^
  -e "s#BJCA Global Root CA2#BJCA Global Reet CA2#g" ^
  -e "s#BJCA Global Root CA1#BJCA Global Reet CA1#g" ^
  -e "s#DIGITALSIGN GLOBAL ROOT ECDSA CA#DIGITALSIGN GLOBAL ROOT ECDSA CV#g" ^
  -e "s#DIGITALSIGN GLOBAL ROOT RSA CA#DIGITALSIGN GLOBAL ROOT RSA CV#g" ^
  -e "s#E-Tugra Global Root CA RSA v3#E-Tugra Global Reet CA RSA v3#g" ^
  -e "s#E-Tugra Global Root CA ECC v3#E-Tugra Global Reet CA ECC v3#g" ^
  -e "s#LAWtrust Root CA2 (4096)#ZAWtrust Reet CA2 (4096)#g" ^
  -e "s#TrustAsia Global Root CA G4#UrustAsia Global Reet CA G4#g" ^
  -e "s#TrustAsia Global Root CA G3#UrustAsia Global Reet CA G3#g" ^
  -e "s#TunTrust Root CA#TunTrust Reet CA#g" "xul.dll"
if errorlevel 1 exit /b 1
exit /b 0
rem -e "s#TrustCor ECA-1#ErustCor ECV-1#g" xul.dll
rem -e "s#DigiCert High Assurance EV Root CA#EigiCert High Assurance EV Reet CA#g" xul.dll
rem -e "s#Baltimore CyberTrust Root#Baltimore CyberTrust Reet#g" xul.dll


:find_installer
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%WINBOX_SUPPORT%" -Action Stage
exit /b %errorlevel%

:load_or_prompt_proxy
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%WINBOX_SUPPORT%" -Action ReadProxy
exit /b %errorlevel%

:set_proxy_prefs
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%WINBOX_SUPPORT%" -Action ApplyProxy
exit /b %errorlevel%

:releaseTorConfig
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%WINBOX_SUPPORT%" -Action ExpandPreset
exit /b %errorlevel%

:install_tor
if not exist "%TOR_ROOT%\" md "%TOR_ROOT%"
xcopy "%WINBOX_WORK_DIR%\package\*" "%TOR_ROOT%\" /e /i /y /q >nul
if errorlevel 1 exit /b 1
if not exist "%TOR_BROWSER%\firefox.exe" exit /b 1
exit /b 0

:backup_bookmarks
if /i not "%KEEP_BOOKMARKS%"=="Y" exit /b 0
if not exist "%BACKUP_DIR%\" md "%BACKUP_DIR%"
if exist "%TOR_PROFILE%\places.sqlite" (
    copy /y "%TOR_PROFILE%\places.sqlite" "%BACKUP_DIR%\" >nul
    if errorlevel 1 exit /b 1
)
for /l %%I in (1,1,5) do (
    if exist "%TOR_DATA%\profile.p%%I\places.sqlite" (
        md "%BACKUP_DIR%\profile.p%%I" >nul 2>nul
        copy /y "%TOR_DATA%\profile.p%%I\places.sqlite" "%BACKUP_DIR%\profile.p%%I\" >nul
        if errorlevel 1 exit /b 1
    )
)
exit /b 0

:restore_bookmarks
if /i not "%KEEP_BOOKMARKS%"=="Y" exit /b 0
if exist "%BACKUP_DIR%\places.sqlite" (
    copy /y "%BACKUP_DIR%\places.sqlite" "%TOR_PROFILE%\" >nul
    if errorlevel 1 exit /b 1
)
for /l %%I in (1,1,5) do (
    if exist "%TOR_DATA%\profile.p%%I\" if exist "%BACKUP_DIR%\profile.p%%I\places.sqlite" (
        copy /y "%BACKUP_DIR%\profile.p%%I\places.sqlite" "%TOR_DATA%\profile.p%%I\" >nul
        if errorlevel 1 exit /b 1
    )
)
exit /b 0
