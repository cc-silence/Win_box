@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion

rem ============================================================
rem IDM 更新脚本（基于旧工具箱脚本改造）
rem ============================================================
rem 参数由 WinBox 更新引擎传入（custom_script 策略）：
rem   %1 安装包完整路径（WinBox 下载后传入）
rem   %2 安装目录（可能为空）
rem   %3 目标目录（可能为空）
rem   %4 软件名称
rem
rem 本脚本执行：
rem   1. 静默运行安装器（/skipdlgs，窗口隐藏）
rem   2. 等待安装进程出现并结束
rem   3. 检测 IDM 安装路径
rem   4. 注册表配置（中文语言、SOCKS5 代理、禁用浏览器集成）
rem   5. 试用重置（CLSID 键 + 注册信息清理）
rem   6. 创建桌面快捷方式
rem ============================================================

set "INSTALLER=%~1"
set "SOFTWARE_NAME=%~4"

rem 验证安装包存在
if not defined INSTALLER (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "未传入安装包路径"}
    exit /b 1
)
if not exist "%INSTALLER%" (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "安装包不存在：%INSTALLER%"}
    exit /b 1
)

echo.
echo [%SOFTWARE_NAME%] 正在安装，请稍候...

rem ============================================================
rem  一、静默运行安装器
rem ============================================================
rem 使用 VBScript 隐藏窗口运行安装器
rem /skipdlgs 是 IDM 官方静默安装参数（Chocolatey 同款）
rem VBScript objShell.Run 第二个参数 0 = 隐藏窗口，True = 等待完成
set "VBS=%TEMP%\idm_install_%RANDOM%.vbs"
echo Set objShell = CreateObject("WScript.Shell") > "%VBS%"
echo objShell.Run "%INSTALLER% /skipdlgs", 0, True >> "%VBS%"
cscript //nologo "%VBS%"
set "VBS_RC=%errorlevel%"
del "%VBS%" >nul 2>nul
if %VBS_RC% neq 0 (
    echo {"success": false, "name": "%SOFTWARE_NAME%", "error": "安装器启动失败"}
    exit /b 1
)

rem ============================================================
rem  二、等待安装进程结束
rem ============================================================
rem IDM 安装器进程是 IDM1.tmp，安装完后会退出
rem 注意：IDMan.exe 是 IDM 主程序，安装后会一直运行，不能等它消失

echo 等待 IDM 安装进程结束...

rem 等待 IDM1.tmp 出现（最多 15 秒）
set "FOUND="
set /a WAIT_COUNT=0
:waitAppear
tasklist | findstr /i "IDM1.tmp" >nul 2>nul
if !errorlevel! equ 0 (
    set "FOUND=1"
    goto :waitDisappear
)
set /a WAIT_COUNT+=1
if !WAIT_COUNT! lss 15 (
    timeout /t 1 /nobreak >nul
    goto :waitAppear
)
rem 15 秒内没出现进程，可能安装已完成
echo 安装进程未检测到，继续后续配置...

:waitDisappear
if not defined FOUND goto :detectPath
echo 安装进程已出现，等待安装完成...

rem 等待 IDM1.tmp 消失（最多 5 分钟 = 300 秒）
set /a WAIT_COUNT=0
:waitDisappearLoop
tasklist | findstr /i "IDM1.tmp" >nul 2>nul
if !errorlevel! neq 0 (
    echo 安装进程已结束。
    goto :detectPath
)
set /a WAIT_COUNT+=1
if !WAIT_COUNT! lss 300 (
    timeout /t 1 /nobreak >nul
    goto :waitDisappearLoop
)
echo 警告：等待超时，安装进程仍在运行，继续后续配置...

:detectPath
rem ============================================================
rem  三、检测 IDM 安装路径
rem ============================================================
set "IDMPath="
set /a RETRY=0
:detectPathLoop
if exist "C:\Program Files\Internet Download Manager\IDMan.exe" set "IDMPath=C:\Program Files\Internet Download Manager"
if exist "C:\Program Files (x86)\Internet Download Manager\IDMan.exe" set "IDMPath=C:\Program Files (x86)\Internet Download Manager"
if defined IDMPath goto :configDone
set /a RETRY+=1
if !RETRY! lss 5 (
    timeout /t 2 /nobreak >nul
    goto :detectPathLoop
)
echo 警告：未检测到 IDM 安装目录，跳过注册表配置和快捷方式创建。
goto :trialReset

:configDone
echo IDM 安装目录：%IDMPath%

rem ============================================================
rem  四、注册表配置
rem ============================================================
echo 正在配置 IDM 注册表...

rem 基本设置
reg add "HKCU\Software\DownloadManager" /v LaunchOnStart /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v LanguageID /t REG_DWORD /d 0x804 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v TipStartUp /t REG_DWORD /d 1 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v TipFilePos /t REG_DWORD /d 0x80 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v RunIEMonitor /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v bHDIShwd /t REG_DWORD /d 1 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v ComplDlgShowing /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v StartDlgShowing /t REG_DWORD /d 1 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v MaxConnectionsNumber /t REG_DWORD /d 0x8 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v NewConnType /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v bQueueSelPnlOnDlLt /t REG_DWORD /d 1 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v bQueueSelPnlOnGAL /t REG_DWORD /d 1 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v bIgnMTCh /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v RememberDuplLinksA /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v ShowTipOnFirstCatch /t REG_DWORD /d 0 /f >nul 2>nul

rem 代理设置：禁用 HTTP/HTTPS/FTP 代理，启用 SOCKS5（127.0.0.1:9141）
reg add "HKCU\Software\DownloadManager" /v UseHttpProxy /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v UseHttpsProxy /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v UseFtpProxy /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v nHttpPrChbSt /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v nFtpPrChbSt /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v nHttpsPrChbSt /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v SocksHost /t REG_SZ /d "127.0.0.1" /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v SocksPort /t REG_SZ /d "9141" /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v bUseSocks /t REG_DWORD /d 1 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v SocksType /t REG_DWORD /d 5 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v Socks5ProxyDNS /t REG_DWORD /d 1 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v nProxyMode /t REG_DWORD /d 0x10 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v kbUPFBoErfCD /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager" /v ExceptionProxyServers /t REG_SZ /d "" /f >nul 2>nul

rem 浏览器集成：全部禁用
reg add "HKCU\Software\DownloadManager\IDMBI\chrome" /v name /t REG_SZ /d "Google Chrome" /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\chrome" /v int /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\Firefox" /v name /t REG_SZ /d "Mozilla Firefox" /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\Firefox" /v int /t REG_DWORD /d 1 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\IEXPLORE" /v name /t REG_SZ /d "Internet Explorer" /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\IEXPLORE" /v int /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\msedge" /v name /t REG_SZ /d "Microsoft Edge" /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\msedge" /v int /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\MicrosoftEdgeCP" /v name /t REG_SZ /d "Microsoft Edge Legacy" /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\MicrosoftEdgeCP" /v int /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\OPERA" /v name /t REG_SZ /d "Opera" /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\OPERA" /v int /t REG_DWORD /d 0 /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\Safari" /v name /t REG_SZ /d "Apple Safari" /f >nul 2>nul
reg add "HKCU\Software\DownloadManager\IDMBI\Safari" /v int /t REG_DWORD /d 0 /f >nul 2>nul

echo 注册表配置完成。

rem ============================================================
rem  五、试用重置（删除 CLSID 键和注册信息）
rem ============================================================
:trialReset
echo 正在重置 IDM 试用状态...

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
    REG DELETE %%# /f >nul 2>nul
)

rem 删除用户注册信息
REG DELETE "HKCU\Software\DownloadManager" /v "FName" /f >nul 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "LName" /f >nul 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "Email" /f >nul 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "Serial" /f >nul 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "CheckUpdtVM" /f >nul 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "tvfrdt" /f >nul 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "LstCheck" /f >nul 2>nul
REG DELETE "HKCU\Software\DownloadManager" /v "scansk" /f >nul 2>nul

echo 试用重置完成。

rem ============================================================
rem  六、创建桌面快捷方式
rem ============================================================
rem Remove the existing desktop shortcut only. Do not create a replacement.
rem ============================================================
del "%userprofile%\Desktop\Internet Download Manager.lnk" /s /q >nul 2>nul

:done
echo.
echo IDM 更新完成。
exit /b 0
