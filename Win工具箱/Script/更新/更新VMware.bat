@echo off &setlocal enabledelayedexpansion &cd /d "%~dp0"
cls &color 0e &mode con: cols=56 lines=18
ver | find /i "10.0">nul && call :SetColor
ver | find /i "10.0">nul && call :cmdÑÕÉ«
REM =====¶¨Òå°æ±¾ºÅ=====
set °æ±¾=1.3


REM =====ÏÂÃæÊÇVMware 17 pro µÄ¼¤»îÂë£¨ÈçÐèÐÞ¸ÄÇë½«=ºóÃæµÄÔ­¼¤»îÂëÉ¾³ý£¬²¢½«ÐÂ¼¤»îÂëÕ³ÌùÔÚ"set ¼¤»îÂë="ºóÃæ£©=====
set ¼¤»îÂë=JU090-6039P-08409-8J0QH-2YR7F


%1 %2
REM =======================¸üÐÂÉèÖÃVMwareÐéÄâ»ú ¿ªÊ¼=========================
:¸üÐÂÉèÖÃVMwareÐéÄâ»ú
cls &color 0A &mode con: cols=70 lines=20

call :¿ªÊ¼»ñÈ¡
echo.
echo. ¡¾¸üÐÂ/°²×°/ÉèÖÃÐéÄâ»ú¡¿   ^|   !vmware°æ±¾!
echo. ___________________________________________________
echo. 
echo.        1¡¢°²×°^|¸üÐÂÐéÄâ»ú      2¡¢ÐÞ¸ÄÄÚÖÃ¼¤»îÂë
echo.
echo.        3¡¢ ×Ô¶¨Òå°²×°           0¡¢ÍË³ö        
echo.
echo.     1¡¢¸üÐÂVMwareÐéÄâ»úÍê³Éºó»á×Ô¶¯ÉèÖÃÊ×Ñ¡Ïî¡£
echo.
echo.     2¡¢%red%ÌáÊ¾£º°²×°ÉèÖÃÍê³Éºó¿ÉÒÔÊÖ¶¯¼ì²éÒ»ÏÂÊ×Ñ¡Ïî¡£%green%
echo.
echo. ___________________________________________________
echo.                                                
choice /c 1230 /n /m "ÇëÑ¡Ôñ£º"

if "!errorlevel!"=="1" goto :Ò»¼ü¸üÐÂÐéÄâ»ú
if "!errorlevel!"=="2" goto :ÐÞ¸Ä¼¤»îÂë

if "!errorlevel!"=="3" (
	:ÖØÐÂÊäÈë
	cls & color 0E
	echo.Ñ¡Ïî[1]ÄÚÖÃÁËÒ»¸övmware17°æ±¾µÄ¼¤»îÂë£¬´ËÑ¡ÏîÖ÷ÒªÊÇ¿ÉÒÔ×ÔÐÐÊäÈë¼¤»îÂë¡£
	echo.
	set /p ¼¤»îÂë=ÇëÊäÈë¼¤»îÂë°´»Ø³µ£º
	if "!¼¤»îÂë!"=="" (
			cls & color 4E
			echo. & echo.¼¤»îÂëÎª¿Õ£¬ÇëÖØÐÂÊäÈë£¡
			pause>nul
			goto :ÖØÐÂÊäÈë
	) else goto :Ò»¼ü¸üÐÂÐéÄâ»ú
)
if "!errorlevel!"=="4" exit



::[====================°²×° ¿ªÊ¼====================]
:Ò»¼ü¸üÐÂÐéÄâ»ú
cls
:: »ñÈ¡¹ÜÀíÔ±È¨ÏÞ
echo.
echo ÕýÔÚ»ñÈ¡¹ÜÀíÔ±È¨ÏÞ...
ping 127.1 -n 2 >nul
Mshta VBScript:CreateObject("Shell.Application").Shellexecute("%~s0","Goto :Ò»¼ü¸üÐÂÐéÄâ»ú2 %fileName%","","runas",1)(Window.Close) & goto :eof

:Ò»¼ü¸üÐÂÐéÄâ»ú2
set fileName=%~3
call :¿ªÊ¼»ñÈ¡
cd /d "%~dp0"

::¼ì²âwmwareÊÇ·ñ´æÔÚ
if not exist "%~dp0VMware-workstation-*.exe" (
	if not exist "!µ±Ç°ÓÃ»§×ÀÃæ!\VMware-workstation-*.exe" (
		cls &color 4E
		echo.&echo.µ±Ç°Î»ÖÃÓë×ÀÃæÉÏ¶¼²»´æÔÚwmware°²×°³ÌÐò£¬Çë°´ÈÎÒâ¼üÍË³ö£¡
		pause>nul
		exit /b
	) else for /f %%i in ('dir /a-d /b "!µ±Ç°ÓÃ»§×ÀÃæ!\VMware-workstation-*.exe"2^>nul') do set "wmwarÃû³Æ=!µ±Ç°ÓÃ»§×ÀÃæ!\%%i"
) else for /f %%i in ('dir /a-d /b "%~dp0VMware-workstation-*.exe"2^>nul') do set "wmwarÃû³Æ=%~dp0\%%i"

cls &color 0A &mode con: cols=84 lines=16
echo.ÕýÔÚ°²×° VMware Workstation ÐéÄâ»ú£¬ÇëÄÍÐÄµÈ´ý5¡ª10·ÖÖÓ×óÓÒ...
echo.
REM echo.°²×°Íê³Éºó»á×Ô¶¯ÖØÆôÏµÍ³£¬ÖØÆôÖ®ºóÇëÊ¹ÓÃÑ¡Ïî¡°°´ [2] ÉèÖÃÐéÄâ»ú¡±ÉèÖÃÒ»ÏÂ¡£
set SubjectProgram=!wmwarÃû³Æ!
call "%~dp0Share\SigCheck.bat"
echo.
REM ¿ªÊ¼°²×°
REM addlocal=all 
"!wmwarÃû³Æ!" /s /v "/qn REBOOT=ReallySuppress eulas_agreed=1 serialnumber=!¼¤»îÂë! datacollection=0 autosoftwareupdate=0"

echo.
echo.VMware Workstation °²×°Íê³É£¡¼´½«×Ô¶¯ÉèÖÃ...
timeout /t 2 >nul
call :¿ªÊ¼»ñÈ¡
start "" "!vmwareÂ·¾¶!\vmware.exe"
echo.
timeout /t 8

:×Ô¶¯ÉèÖÃÐéÄâ»ú
taskkill /f /im vmware.exe >nul 2>nul
cls
(
echo..encoding = "GBK"
echo.pref.dataCollectionEnabled.epoch = "5910"
echo.pref.dataCollectionEnabled = "FALSE"
echo.pref.autoSoftwareUpdatePermission.epoch = ""
echo.pref.autoSoftwareUpdatePermission = "deny"
echo.pref.componentDownloadPermission.epoch = ""
echo.pref.componentDownloadPermission = "deny"
echo.pref.keyboardAndMouse.vmHotKey.enabled = "FALSE"
echo.pref.keyboardAndMouse.vmHotKey.count = "0"
echo.pref.defaultVirtualHW.productCompatibility = "esx"
echo.pref.ws.session.window.count = "1"
echo.pref.ws.session.window0.tab.count = "1"
echo.pref.ws.session.window0.tab0.dest = ""
echo.pref.ws.session.window0.tab0.file = ""
echo.pref.ws.session.window0.tab0.type = "home"
echo.pref.ws.session.window0.tab0.cnxType = "vmdb"
echo.pref.ws.session.window0.tab0.focused = "TRUE"
echo.pref.ws.session.window0.sidebar = "TRUE"
echo.pref.ws.session.window0.sidebar.width = "200"
echo.pref.ws.session.window0.statusBar = "TRUE"
echo.pref.ws.session.window0.tabs = "TRUE"
echo.pref.ws.session.window0.thumbnailBar = "FALSE"
echo.pref.ws.session.window0.thumbnailBar.size = "100"
echo.pref.ws.session.window0.thumbnailBar.view = "opened-vms"
echo.pref.ws.session.window0.maximized = "FALSE"
echo.pref.lastUpdateCheckSec = "1682073580"
echo.pref.downloadProxy.source = "url"
echo.pref.downloadProxy = "socks://123.0.0.1:6789/"
echo.pref.screenCapture.saveToClipboard = "FALSE"
echo.pref.hostMRU.saveCredentials = "FALSE"
echo.pref.useAeroPeekThumbnails = "FALSE"
echo.pref.gamingMouseMode = "absoluteMouse"
)>"C:\Users\!µ±Ç°ÓÃ»§Ãû!\AppData\Roaming\VMware\preferences.ini"

cls
:: »ñÈ¡¹ÜÀíÔ±È¨ÏÞ
echo.
echo ÕýÔÚ»ñÈ¡¹ÜÀíÔ±È¨ÏÞ...
ping 127.1 -n 2 >nul
Mshta VBScript:CreateObject("Shell.Application").Shellexecute("%~s0","Goto :×Ô¶¯ÉèÖÃÐéÄâ»ú2 %fileName%","","runas",1)(Window.Close) & goto :eof

:×Ô¶¯ÉèÖÃÐéÄâ»ú2
set fileName=%~3
call :¿ªÊ¼»ñÈ¡
cls
echo.ÕýÔÚÉèÖÃ VMware ÐéÄâ»ú£¬ÇëÄÍÐÄµÈ´ý...
echo.

if not exist "C:\Users\!µ±Ç°ÓÃ»§Ãû!\AppData\Roaming\VMware" (
	md "C:\Users\!µ±Ç°ÓÃ»§Ãû!\AppData\Roaming\VMware"
)

(
echo..encoding = "GBK"
echo.prefvmx.minVmMemPct = "50"
echo.priority.grabbed = "high"
echo.authd.client.port = "903"
echo.authd.proxy.nfc = "vmware-hostd:ha-nfc"
echo.installerDefaults.dataCollectionEnabled = "FALSE"
echo.installerDefaults.dataCollectionEnabled.epoch = "5910"
echo.mainMem.partialLazySave = "FALSE"
echo.mainMem.partialLazyRestore = "FALSE"
echo.mainMem.useNamedFile = "FALSE"
echo.tools.upgrade.policy = "manual"
)>"C:\ProgramData\VMware\VMware Workstation\config.ini"

(
echo.
echo.printers.enabled = "FALSE"
)>"C:\ProgramData\VMware\VMware Workstation\settings.ini"

::Ð¶ÔØ¶àÓàvmwareÉú³ÉµÄÍø¿¨
if defined vmwareÂ·¾¶ (
	cd /d "%vmwareÂ·¾¶%\" && (
		start /wait vnetlib -- remove adapter vmnet1
		start /wait vnetlib -- remove dhcp vmnet1
		start /wait vnetlib -- remove nat vmnet1
		
		start /wait vnetlib -- remove adapter vmnet8
		start /wait vnetlib -- remove dhcp vmnet8
		start /wait vnetlib -- remove nat vmnet8
	)
)

cls
echo.ÉèÖÃÍê³É£¡
timeout /t 3 >nul

call :BlockVMware

start "" "!vmwareÂ·¾¶!\vmware.exe"
echo.
echo 5Ãëºó×Ô¶¯ÍË³ö
timeout /t 5
exit
REM =======================¸üÐÂÉèÖÃVMwareÐéÄâ»ú ½áÊø=========================

REM ==============================»ñÈ¡°æ±¾ ¿ªÊ¼==============================
:¿ªÊ¼»ñÈ¡
:: »ñÈ¡ÓÃ»§Ãû
for /f "tokens=1 delims=> " %%i in ('quser ^| find /i "console"') do (set µ±Ç°ÓÃ»§Ãû=%%i)
set "µ±Ç°ÓÃ»§×ÀÃæ=C:\Users\!µ±Ç°ÓÃ»§Ãû!\Desktop"

::¶¨ÒåvmwareÂ·¾¶
if exist "C:\Program Files\VMware\VMware Workstation\" set "vmwareÂ·¾¶=C:\Program Files\VMware\VMware Workstation"
if exist "C:\Program Files (x86)\VMware\VMware Workstation\" set "vmwareÂ·¾¶=C:\Program Files (x86)\VMware\VMware Workstation"

for /f "usebackq tokens=*" %%i in (`PowerShell.exe -Command "(Get-Item 'C:\Program Files (x86)\VMware\VMware Workstation\vmware.exe').VersionInfo.ProductVersion" 2^>nul`) do (
    for /f "tokens=1,2,3 delims=." %%a in ("%%i") do (
        set "vmware°æ±¾=VMware°æ±¾£º%%a.%%b.%%c"
    )
)
goto :eof
REM ==============================»ñÈ¡°æ±¾ ¿ªÊ¼==============================


REM ######################Éè¶¨ÎÄ×ÖÑÕÉ«´úÂë ¿ªÊ¼######################
:cmdÑÕÉ«
::ÉèÖÃCMD×ÖÌå´óÐ¡
set rr="HKCU\Console\%%SystemRoot%%_system32_cmd.exe"
::´úÂëÒ³
reg add %rr% /v "CodePage" /t REG_DWORD /d 0x000003a8 /f >nul 2>nul
REM ::×ÖÌåÑÕÉ«
reg add %rr% /v "ColorTable06" /t REG_DWORD /d 0x0000dec1 /f >nul 2>nul
reg add %rr% /v "ColorTable10" /t REG_DWORD /d 0x000cff19 /f >nul 2>nul
reg add %rr% /v "ColorTable14" /t REG_DWORD /d 0x0001ffff /f >nul 2>nul
reg add %rr% /v "ScreenColors" /t REG_DWORD /d 0x0000000e /f >nul  2>nul
::×ÖÌåÃû×Ö
reg add %rr% /v "FaceName" /t REG_SZ /d ºÚÌå /f >nul 2>nul
::×ÖÌå
reg add %rr% /v "FontFamily" /t REG_DWORD /d 0x00000036 /f >nul 2>nul
::×ÖÌå´óÐ¡
reg add %rr% /v "FontSize" /t REG_DWORD /d 0x00120000 /f >nul  2>nul
::´°¿Ú´óÐ¡
reg add %rr% /v "FontWeight" /t REG_DWORD /d 0x00000190 /f >nul  2>nul
reg add %rr% /v "ScreenBufferSize" /t REG_DWORD /d 0x03e70064 /f >nul  2>nul
reg add %rr% /v "WindowSize" /t REG_DWORD /d 0x001c0064 /f >nul  2>nul
goto :eof
:: ######################cmdÑÕÉ« ½áÊø######################

:: Éè¶¨ÎÄ×ÖÑÕÉ«´úÂë
:SetColor
set colors=dkblack=[30m,dkred=[31m,dkgreen=[32m,dkyellow=[33m,dkblue=[34m,dkpurple=[35m,dkcyan=[36m,colors=
set "%colors:,=" & set "%"
set colors=grey=[90m,red=[91m,green=[92m,yellow=[93m,blue=[94m,purple=[95m,cyan=[96m,white=[97m,colors=
set "%colors:,=" & set "%"
set colors=bgblack=[40m,bgred=[41m,bggreen=[42m,bgyellow=[43m,bgblue=[44m,bgpurple=[45m,bgcyan=[46m,bgwhite=[47m,colors=
set "%colors:,=" & set "%"
set colors=bggrey=[100m,bglred=[101m,bglgreen=[102m,bglyellow=[103m,bglblue=[104m,bglpurple=[105m,bglcyan=[106m,bglwhite=[107m,colors=
set "%colors:,=" & set "%"
exit /b
:: ######################Éè¶¨ÎÄ×ÖÑÕÉ«´úÂë ½áÊø######################

:ÐÞ¸Ä¼¤»îÂë
start "" notepad ¸üÐÂVMware.bat
exit

:: ·À»ðÇ½×èÖ¹VMware
:BlockVMware

:: ¼ì²éµ±Ç°ÊÇ·ñÔÊÐíVMware
netsh advfirewall firewall show rule name="VMware Authd Service" >nul 2>nul && (
	reg query "HKU\S-1-5-19\Environment" >nul 2>nul || (
		Mshta VBScript:CreateObject^("Shell.Application"^).Shellexecute^("%~f0","goto :BlockVMware","","runas",1^)^(Window.Close^) & goto :eof
	)
	netsh advfirewall firewall set rule name="VMware Authd Service" new program="C:\Program Files (x86)\VMware\VMware Workstation\vmware-authd.exe" profile=domain dir=in action=block enable=yes >nul
	netsh advfirewall firewall set rule name="VMware Authd Service (×¨ÓÃ)" new program="C:\Program Files (x86)\VMware\VMware Workstation\vmware-authd.exe" profile=private dir=in action=block enable=yes >nul
	exit
)
exit /b


:eof