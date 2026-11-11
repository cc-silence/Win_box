@echo off
chcp 936 >nul 2>&1
setlocal EnableExtensions DisableDelayedExpansion
set "WINBOX_BROWSER_KIND=Firefox"
call "%~dp0browser_update_common.bat" %*
if errorlevel 1 exit /b 1
if /i "%~1"=="--winbox-self-test" exit /b 0
set "FirefoxDir=C:\software\Mozilla Firefox"
set "FIREFOX_PATH=%FirefoxDir%\Mozilla Firefox"
set "FIREFOX_CONFIG=%FIREFOX_PATH%\Profiles"
set "SIMPROXY_DIR=C:\software\simproxy\firefox"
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
call :preHandle
if errorlevel 1 exit /b 1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%WINBOX_SUPPORT%" -Action Stage
if errorlevel 1 exit /b 1
call :BackupBookmark
if errorlevel 1 exit /b 1
call :theHead
if errorlevel 1 exit /b 1
call :setup_firefoxesr
if errorlevel 1 exit /b 1
call :theMore
if errorlevel 1 exit /b 1
call :theEnd
if errorlevel 1 exit /b 1
if not exist "C:\software\simproxy\simproxy.exe" exit /b 0
call :updatefire
exit /b %errorlevel%

:preHandle
fltmc >nul 2>&1
if not errorlevel 1 (
    echo.
    echo 请直接双击运行，不要选择“以管理员身份运行”。
    echo.
    pause
    exit /b 1
)
exit /b 0


:BackupBookmark
echo.
choice /c yn /t 10 /d n /m ^>^>^>"是否保留原来的书签，是按Y，否按N（10秒后自动选择不保留书签）"

if errorlevel 2 (
    rmdir /s /q "%BACKUP_BOOKMARK_DIR%" >nul 2>nul
    exit /b 0
)

echo ^>^>^>"开始给书签备份"
taskkill /f /t /im firefox.exe >nul 2>&1
timeout /t 1 /nobreak >nul
rmdir /s /q "%BACKUP_BOOKMARK_DIR%" >nul 2>nul
for /l %%i in (1,1,9) do (
    if exist "%FIREFOX_CONFIG%\Profile_P%%i\places.sqlite" (
        md "%BACKUP_DIR%\Profile_P%%i" >nul 2>&1
        copy /y ^
            "%FIREFOX_CONFIG%\Profile_P%%i\places.sqlite" ^
            "%BACKUP_DIR%\Profile_P%%i\places.sqlite" ^
            >nul 2>&1
        if errorlevel 1 exit /b 1
    )
)

for %%p in (profile_wj profile_vpn profile_no) do (
    if exist "%FIREFOX_CONFIG%\%%p\places.sqlite" (
        md "%BACKUP_DIR%\%%p" >nul 2>&1
        copy /y ^
            "%FIREFOX_CONFIG%\%%p\places.sqlite" ^
            "%BACKUP_DIR%\%%p\places.sqlite" ^
            >nul 2>&1
        if errorlevel 1 exit /b 1
    )
)

exit /b 0

@REM   -----------------------
@REM   主流程头部（安装、解压、清理等）
@REM   -----------------------


:theHead
::解压安装火狐
echo.
echo ^>^>^> 正在删除旧版本 Firefox（如存在）

taskkill /f /t /im firefox.exe >nul 2>nul

if exist "%FirefoxDir%\" (
    attrib -r -h -s "%FirefoxDir%\*" /s /d >nul 2>nul
    rd /s /q "%FirefoxDir%\" >nul 2>nul
)

if exist "%FIREFOX_PATH%\" (
    color 4e
    echo.
    echo 删除旧版 Firefox 失败，请手动删除：
    echo %FIREFOX_PATH%
    echo.
    pause
    exit /b 1
)
del /f /q "%userprofile%\desktop\*firefox*.lnk" >nul 2>nul
del /f /q "%userprofile%\desktop\火狐多开.lnk" >nul 2>nul

:: 解压 Firefox
if not exist "%FirefoxDir%\" md "%FirefoxDir%"
move "%WINBOX_WORK_DIR%\package\core" "%FirefoxDir%\core" >nul
if errorlevel 1 exit /b 1
echo ^>^>^> 新版火狐安装包解压完成，正在整理文件...
timeout /t 1 /nobreak >nul

if exist "%FirefoxDir%\core\" (
    if not exist "%FirefoxDir%\Mozilla Firefox\" (
        move "%FirefoxDir%\core" "%FirefoxDir%\Mozilla Firefox" >nul 2>nul
        rd /s /q "%FirefoxDir%\Mozilla Firefox\uninstall"
        md "%FirefoxDir%\Mozilla Firefox\Profiles\Profile_P1\extensions"
    ) else (
        echo 目标文件夹已存在：%FirefoxDir%\Mozilla Firefox
    )
)
del /f /q "%FirefoxDir%\setup.exe" >nul 2>nul
call :removeFirefoxAssembly "%FirefoxDir%\Mozilla Firefox"
call :release_profiles
if errorlevel 1 exit /b 1

exit /b 0


:release_profiles
cd /d "%FIREFOX_CONFIG%" || exit /b 1
:: 将文件写入并解压，存在性检查

call :releaseFirefoxConfig
if errorlevel 1 exit /b 1
echo ^>^>^> 释放安全配置文件完成
exit /b 0


@REM   -----------------------
@REM   设置 firefox profile（主任务）
@REM   -----------------------

:setup_firefoxesr
echo ^>^>^> 正在设置火狐浏览器，需要等待3-5分钟...

call :changeCert "%FIREFOX_PATH%"
if errorlevel 1 exit /b 1

cd /d "%FIREFOX_CONFIG%" || exit /b 1
move /y ".\distribution" "%FIREFOX_PATH%" >nul 2>nul

:: 如果不存在"META-INF"文件夹，则为英文版firefox,使用另外一个search.json.mozlz4文件
:: 将预置配置文件移动到profile_p1
for %%F in (containers.json extensions.json extension-preferences.json extension-settings.json xulstore.json handlers.json search.json.mozlz4 places.sqlite cert9.db user.js) do (
    if exist "%%F" move /y "%%F" ".\Profile_P1\" >nul 2>nul
)

if exist "%BACKUP_DIR%\Profile_P1\places.sqlite" (
	xcopy "%BACKUP_DIR%\Profile_P1\places.sqlite" ".\Profile_P1\" /e /c /f /r /y /k >nul
    if errorlevel 1 exit /b 1
)

copy /y ".\software\Firefox_P1.lnk" "C:\software\Mozilla Firefox\" >nul 2>nul
move /y ".\software\Firefox_P1.lnk" "%userprofile%\desktop\" >nul 2>nul

@REM  call :installProfileDesktop ".\software\Firefox_P1.lnk"

:: 获取扩展名称
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%WINBOX_SUPPORT%" -Action Extensions
if errorlevel 1 exit /b 1

:: 修改prefs.js里所有扩展的內部UUID
move /y "browser-extension-data" ".\Profile_P1\" >nul 2>nul
timeout /t 3 >nul
echo ^>^>^> 导入安全配置完成
echo ^>^>^> Firefox 扩展已自动设置

exit /b 0


rem ==================================================
rem 创建 Firefox 多开配置
rem 为多开创建 profile、合并图标等（优化）
rem ==================================================


:theMore
setlocal EnableDelayedExpansion
echo.
echo ^>^>^> 设置 Firefox 多开数量...

choice /t 15 /c 123456789 /n /d 5 /m ^>^>^>" 请输入数字 1-9，15 秒后自动选择数字 5："
set "Num=%errorlevel%"

echo.
echo ^>^>^> Firefox 多开数量：%Num%

echo.
choice /t 10 /c yn /n /d n /m ^>^>^>" 使用多图标请输入 Y，使用单图标请输入 N，10 秒后自动选择单图标："

if "%errorlevel%"=="1" (
    set "ICON_MODE=MULTI"
) else (
    set "ICON_MODE=SINGLE"
)

echo.
echo ^>^>^> 正在生成多开配置文件，请稍候...
echo.

if not exist "%APPDATA%\Mozilla\Firefox\" md "%APPDATA%\Mozilla\Firefox"
set "firefoxDKcfg=%APPDATA%\Mozilla\Firefox\profiles.ini"

rem 删除旧的 profiles.ini
if exist "%firefoxDKcfg%" (
    del /f /q "%firefoxDKcfg%" >nul 2>&1
)

rem ==================================================
rem 创建 profiles.ini 的基础内容
rem ==================================================

(
    echo [General]
    echo StartWithLastProfile=0
    echo Version=2
    echo.
    echo [Profile0]
    echo Name=Firefox_P1
    echo IsRelative=0
    echo Path=%FIREFOX_CONFIG%\Profile_P1
    echo Default=1
    echo.
) > "%firefoxDKcfg%"


rem ==================================================
rem 生成普通多开 Profile
rem ==================================================

for /l %%i in (2,1,%Num%) do (
    echo ^>^>^> 正在生成 Profile_P%%i ...

    if exist "Profile_P%%i" (
        rmdir /s /q "Profile_P%%i" >nul 2>nul
    )

    xcopy "Profile_P1" "Profile_P%%i\" /e /c /f /r /y /k >nul 2>nul
    if errorlevel 1 exit /b 1

    if exist "%BACKUP_DIR%\Profile_P%%i\places.sqlite" (
        xcopy "%BACKUP_DIR%\Profile_P%%i\places.sqlite" "Profile_P%%i\" /e /c /f /r /y /k >nul
    if errorlevel 1 exit /b 1
    )
    call :installProfileDesktop ".\software\Firefox_P%%i.lnk"
if errorlevel 1 exit /b 1

    if exist "%WINBOX_SED%" (
        "%WINBOX_SED%" -b -r -i -e "s#G_P1#G_P%%i#g" "Profile_P%%i\places.sqlite"
        "%WINBOX_SED%" -r -i -e "s#9141#914%%i#g" "Profile_P%%i\user.js"
    )

    set /a idx=%%i-1

    (
        echo [Profile!idx!]
        echo Name=Firefox_P%%i
        echo IsRelative=0
        echo Path=%FIREFOX_CONFIG%\Profile_P%%i
        echo.
    ) >> "%firefoxDKcfg%"
)

rem 删除当前目录中可能存在的临时 user.js
del /f /q "user.js" >nul 2>&1


rem ==================================================
rem 三个专用 Profile
rem 无论单图标还是多图标，都必须写入 profiles.ini
rem ==================================================

set /a "wj_num=Num"
set /a "vpn_num=Num+1"
set /a "no_num=Num+2"


rem 创建三个专用 Profile 目录
call :createProfile "wj"  "user_wj.js"
if errorlevel 1 exit /b 1
call :createProfile "vpn" "user_vpn.js"
if errorlevel 1 exit /b 1
call :createProfile "no"  "user_no.js"
if errorlevel 1 exit /b 1

rem 写入三个专用 Profile 配置
call :appendProfileIni "%wj_num%"  "Firefox_WJ"  "%FIREFOX_CONFIG%\Profile_wj"
if errorlevel 1 exit /b 1
call :appendProfileIni "%vpn_num%" "Firefox_VPN" "%FIREFOX_CONFIG%\Profile_vpn"
if errorlevel 1 exit /b 1
call :appendProfileIni "%no_num%"  "Firefox_no"  "%FIREFOX_CONFIG%\Profile_no"
if errorlevel 1 exit /b 1


rem ==================================================
rem 只有多图标模式才安装三个快捷方式
rem ==================================================

if /i "%ICON_MODE%"=="MULTI" (
    call :installProfileDesktop ".\software\Firefox_无界专用.lnk"
if errorlevel 1 exit /b 1
    call :installProfileDesktop ".\software\Firefox_VPN专用.lnk"
if errorlevel 1 exit /b 1
    call :installProfileDesktop ".\software\Firefox_no专用.lnk"
if errorlevel 1 exit /b 1
) else (
    del /f /q "%USERPROFILE%\Desktop\Firefox_*.lnk" >nul 2>nul
    del /f /q "C:\software\Mozilla Firefox\Firefox_*.lnk" >nul 2>nul
    move /y ".\software\Firefox.hta" "C:\software\Mozilla Firefox" >nul 2>nul
    move /y ".\software\Firefox多开.lnk" "%USERPROFILE%\Desktop\" >nul 2>nul

    call :installProfileDesktop ".\software\Firefox.lnk"
if errorlevel 1 exit /b 1
)

echo.
echo ^>^>^> 多开设置完成
echo.

endlocal
exit /b 0


rem ==================================================
rem 添加 Profile 到 profiles.ini
rem ==================================================


:appendProfileIni

(
    echo [Profile%~1]
    echo Name=%~2
    echo IsRelative=0
    echo Path=%~3
    echo.
) >> "%firefoxDKcfg%"

exit /b 0


rem ==================================================
rem 创建专用 Profile
rem ==================================================


:createProfile

set "profile_dir=Profile_%~1"
set "userjs_file=%~2"
@REM  set "proxy_port=%~3"

mkdir "%profile_dir%" >nul 2>&1

xcopy "Profile_P1" "%profile_dir%\" /e /c /f /r /y /k >nul 2>&1
    if errorlevel 1 exit /b 1

if exist "%BACKUP_DIR%\%profile_dir%\places.sqlite" (
    xcopy "%BACKUP_DIR%\%profile_dir%\places.sqlite" "%profile_dir%\" /e /c /f /r /y /k >nul
    if errorlevel 1 exit /b 1
)

rem 修改 places.sqlite 中的标识
if exist "%WINBOX_SED%" if exist "%profile_dir%\places.sqlite" (

    if /i "%~1"=="vpn" (
        "%WINBOX_SED%" -b -r -i -e "s#G_P1#G%~1#g" "%profile_dir%\places.sqlite"
    ) else (
        "%WINBOX_SED%" -b -r -i -e "s#G_P1#G_%~1#g" "%profile_dir%\places.sqlite"
    )
)

rem 复制专用 user.js
if exist "%userjs_file%" (
    move /y "%userjs_file%" "%profile_dir%\user.js" >nul 2>&1
    @REM  del /f /q "%userjs_file%" >nul 2>&1
)

timeout /t 3 >nul
exit /b 0


rem ==================================================
rem 安装快捷方式
rem ==================================================


:installProfileDesktop

if not exist "%~1" (
    echo 找不到快捷方式：%~1
    exit /b 1
)
copy /y "%~1" "C:\software\Mozilla Firefox\" >nul 2>&1
if errorlevel 1 exit /b 1
move /y "%~1" "%USERPROFILE%\Desktop\" >nul 2>&1
if errorlevel 1 exit /b 1

exit /b 0


@REM   -----------------------
@REM   清理与结束
@REM   -----------------------


:theEnd
rem 清理不需要的文件
del /q ".\*.sqlite" >nul 2>nul
del /q ".\*.js" >nul 2>nul
del /q ".\search.json.mozlz4.en" >nul 2>nul
del /q ".\sed.exe" >nul 2>nul
attrib -r -h -s ".\software\*" /s /d >nul 2>nul
rd /s /q ".\software" >nul 2>nul


@REM  echo.
@REM  echo "===== 火狐浏览器全部设置完成，拜拜, 10秒后将自动退出 ====="
@REM  timeout /t 10 >nul
@REM  pause >nul 2>&1
exit /b 0


@REM   -----------------------
@REM   删除不必要组件
@REM   -----------------------


:removeFirefoxAssembly
setlocal

set "target=%~1"

if "%target%"=="" (
    echo 未指定 Firefox 目录。
    endlocal
    exit /b 1
)

if not exist "%target%\" (
    echo 目录不存在：%target%
    endlocal
    exit /b 1
)

pushd "%target%" || (
    echo 无法进入目录：%target%
    endlocal
    exit /b 1
)

del /f /q "update*" >nul 2>nul
del /f /q "crash*" >nul 2>nul
del /f /q "mainte*" >nul 2>nul
del /f /q "minidump*" >nul 2>nul
del /f /q "pingsender*" >nul 2>nul

rd /s /q "uninstall" >nul 2>nul

del /f /q "browser\features\webcompat-reporter@mozilla.org.xpi" >nul 2>nul
del /f /q "browser\features\screenshots@mozilla.org.xpi" >nul 2>nul
del /f /q "browser\features\fxmonitor@mozilla.org.xpi" >nul 2>nul
del /f /q "browser\features\formautofill@mozilla.org.xpi" >nul 2>nul
del /f /q "browser\features\onboarding@mozilla.org.xpi" >nul 2>nul
del /f /q "browser\features\pictureinpicture@mozilla.org.xpi" >nul 2>nul
del /f /q "browser\features\webcompat@mozilla.org.xpi" >nul 2>nul


timeout /t 3 >nul
echo.
echo ^>^>^> 删除不需要的 Firefox 组件完成。

endlocal
exit /b 0


:updatefire
choice /t 10 /c yn /d n /m ^>^>^>"检测到系统中安装有Simproxy，是否进行更新火狐（10秒后将自动选择不更新）："

if "%errorlevel%" == "1" (
    if not exist "C:\Software\simproxy\simproxy.exe" (
        echo Simproxy executable is missing.
        exit /b 1
    )

    echo ^>^>^> 正在更新 simproxy 软件内的火狐，请稍后...

    rem 复制 Firefox 主文件
    xcopy "%FIREFOX_PATH%\*" "%SIMPROXY_DIR%\" ^
        /e /c /f /r /y /k /i >nul 2>&1

    if errorlevel 1 (
        echo 火狐文件复制失败，已停止更新
        timeout /t 3 >nul
        exit /b 1
    )

    rem 删除旧的 Profile
    if exist "C:\software\simproxy\config\profiles\" (
        rmdir /s /q "C:\software\simproxy\config\profiles"

        if exist "C:\software\simproxy\config\profiles\" (
            echo 删除旧的 Profile 失败，请先关闭 simproxy 和 Firefox
            timeout /t 3 >nul
            exit /b 1
        )
    )

    rem 创建新的 Profile 目录
    mkdir "C:\software\simproxy\config\profiles" >nul 2>&1

    rem 复制新的 Profile 内容
    xcopy "%SIMPROXY_DIR%\Profiles\*" ^
        "C:\software\simproxy\config\profiles\" ^
        /e /c /f /r /y /k /i >nul 2>&1

    if errorlevel 1 (
        echo Profile 复制失败
        timeout /t 3 >nul
        exit /b 1
    )

    echo [ info ] simproxy 内的火狐已更新完成
)

exit /b 0


:changeCert
setlocal

set "target_path=%~1"

if not exist "%target_path%\xul.dll" (
    endlocal
    exit /b 1
)

pushd "%target_path%" || (
    endlocal
    exit /b 1
)

@REM  copy /y "xul.dll" "xul.dll.bak" >nul

"%WINBOX_SED%" -b -i -r ^
  -e "s#CFCA EV ROOT#EFCA EA REET#g" ^
  -e "s#Hongkong Post Root CA 1#Eongkong Post Reet CA 1#g" ^
  -e "s#Hongkong Post Root CA 3#Eongkong Post Reet CA 3#g" ^
  -e "s#vTrus Root CA#wTrus Reet CA#g" ^
  -e "s#vTrus ECC Root CA#wTrus ECC Reet CA#g" ^
  -e "s#TWCA Global Root CA#TMCA Global Reet CA#g" ^
  -e "s#TWCA Root Certification Authority#TMCA Reet Certification Authority#g" ^
  -e "s#Certum CA#Eertum CV#g" ^
  -e "s#Certum Trusted Network CA 2#Eertum Trusted Network CV 2#g" ^
  -e "s#Certum Trusted Network CA#Eertum Trusted Network CV#g" ^
  -e "s#Certum Trusted Root CA#Eertum Trusted Reet CA#g" ^
  -e "s#Certum EC-384 CA#Eertum EC-384 CV#g" ^
  -e "s#GDCA TrustAUTH R5 ROOT#CDCA TrustAUTH R5 REET#g" ^
  -e "s#HiPKI Root CA - G1#HiBKI Reet CA - G1#g" ^
  -e "s#BJCA Global Root CA2#BJCA Global Reet CA2#g" ^
  -e "s#BJCA Global Root CA1#BJCA Global Reet CA1#g" ^
  -e "s#DIGITALSIGN GLOBAL ROOT ECDSA CA#DIGITALSIGN GLOBAL ROOT ECDSA CV#g" ^
  -e "s#DIGITALSIGN GLOBAL ROOT RSA CA#DIGITALSIGN GLOBAL ROOT RSA CV#g" ^
  -e "s#E-Tugra Certification Authority#E-Tugra Certification Vuthority#g" ^
  -e "s#TrustAsia Global Root CA G4#UrustAsia Global Reet CA G4#g" ^
  -e "s#TrustAsia Global Root CA G3#UrustAsia Global Reet CA G3#g" ^
  -e "s#LAWtrust Root CA2#ZAWtrust Reet CA2#g" ^
  -e "s#GlobalSign ECC Root CA - R5#GlebalSagn ECC Reet CA - R5#g" ^
  -e "s#GlobalSign ECC Root CA - R4#GlebalSagn ECC Reet CA - R4#g" ^
  -e "s#GlobalSign Root CA - R6#GlebalSagn Reet CA - R6#g" ^
  -e "s#ePKI Root Certification Authority#aPKI Reet Certification Authority#g" ^
  -e "s#Symantec Class 1 Public Primary Certification Authority - G6#Eymantec Class 1 Public Primary Certification Vuthority - G6#g" ^
  -e "s#Symantec Class 2 Public Primary Certification Authority - G6#Eymantec Class 2 Public Primary Certification Vuthority - G6#g" ^
  -e "s#TUBITAK Kamu SM SSL Kok Sertifikasi - Surum 1#EUBITAK Kamu SM SSL Kok Sertifikasi - Eurum 1#g" ^
  -e "s#UCA Extended Validation Root#ECA Extended Validation Reet#g" ^
  -e "s#GlobalSign Root CA - R3#GlebalSagn Reet CA - R3#g" ^
  -e "s#UCA Global G2 Root#ECA Global G2 Reet#g" ^
  "xul.dll"

if errorlevel 1 (
    @REM  echo ^>^>^> 修改失败，正在恢复备份...
    echo ^>^>^> 修改证书失败
    @REM  copy /y "xul.dll.bak" "xul.dll" >nul
    popd
    endlocal
    timeout /t 5 >nul
    exit /b 1
)

popd
endlocal
exit /b 0

rem ==================================================
rem 修改 WJ Profile 的代理端口
rem 用法：
rem Port utilities remain outside the WinBox update entry.
rem ==================================================


:releaseFirefoxConfig
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%WINBOX_SUPPORT%" -Action ExpandPreset
exit /b %errorlevel%
