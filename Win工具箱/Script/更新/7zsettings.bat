:版本:01
@ECHO OFF
title %~n0 & color 0a
MODE con: COLS=60 lines=28
IF NOT EXIST %USERPROFILE%\AppData\Local\Temp MD %USERPROFILE%\AppData\Local\Temp
REM --------------------检测管理员权限 开始--------------------
set file=%temp%\adm.%RANDOM%.vbs
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
  (echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "s1", "", "runas", 1)>%file%
  start "" /WAIT %file%
  del %file%>nul 2>&1
  goto :eof
)
REM --------------------检测管理员权限 结束--------------------
rem 关联格式
set var=7z zip rar 001 cab xz txz lzma tar cpio bz2 bzip2 tbz2 tbz gz gzip tgz tpz z taz lzh lha rpm deb arj wim swm esd fat ntfs dmg hfs xar squashfs apfs
for %%a in (%var%) do (
	reg add	HKCU\SOFTWARE\Classes\.%%a /ve /d "7-Zip.%%a" /f >nul
	reg add HKCU\SOFTWARE\Classes\7-Zip.%%a /ve /d "%%a Archive" /f >nul
	reg add HKCU\SOFTWARE\Classes\7-Zip.%%a\shell /f >nul
	reg add HKCU\SOFTWARE\Classes\7-Zip.%%a\shell\open /f >nul
	reg add HKCU\SOFTWARE\Classes\7-Zip.%%a\shell\open\command /f >nul
	reg add HKCU\SOFTWARE\Classes\7-Zip.%%a\shell\open\command /ve /d "\"C:\Program Files\7-Zip\7zFM.exe\" \"%%1"\" /f >nul
	reg add HKCR\.%%a /ve /d "7-Zip.%%a" /f >nul
	reg add HKCR\7-Zip.%%a /ve /d "%%a Archive" /f >nul
	reg add HKCR\7-Zip.%%a\shell /f >nul
	reg add HKCR\7-Zip.%%a\shell\open /f >nul
	reg add HKCR\7-Zip.%%a\shell\open\command /ve /d "\"C:\Program Files\7-Zip\7zFM.exe\" \"%%1"\" /f >nul
)
reg add "HKEY_CURRENT_USER\Software\7-Zip" /v "LargePages" /t REG_DWORD /d "0x1" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\Compression" /v "Archiver" /t REG_SZ /d "7z" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\Compression" /v "EncryptHeaders" /t REG_DWORD /d "0x1" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\Compression" /v "Level" /t REG_DWORD /d "0x5" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\Compression" /v "ShowPassword" /t REG_DWORD /d "0x1" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\Compression\Options\7z" /v "BlockSize" /t REG_DWORD /d "0x40" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\Compression\Options\7z" /v "Level" /t REG_DWORD /d "0x9" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM" /v "AlternativeSelection" /t REG_DWORD /d "0x0" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM" /v "FlatViewArc0" /t REG_DWORD /d "0x0" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM" /v "FlatViewArc1" /t REG_DWORD /d "0x0" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM" /v "FullRow" /t REG_DWORD /d "0x0" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM" /v "ListMode" /t REG_DWORD /d "0x303" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM" /v "ShowDots" /t REG_DWORD /d "0x0" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM" /v "ShowGrid" /t REG_DWORD /d "0x0" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM" /v "ShowRealFileIcons" /t REG_DWORD /d "0x0" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM" /v "ShowSystemMenu" /t REG_DWORD /d "0x1" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM" /v "SingleClick" /t REG_DWORD /d "0x0" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\FM\Columns" /v "RootFolder" /t REG_BINARY /d "0100000000000000010000000400000001000000a0000000" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\Options" /v "ContextMenu" /t REG_DWORD /d "0x80000167" /f
reg add "HKEY_CURRENT_USER\Software\7-Zip\Options" /v "MenuIcons" /t REG_DWORD /d "0x1" /f
reg delete "HKEY_CURRENT_USER\Software\7-Zip\Compression" /v ArcHistory /f
