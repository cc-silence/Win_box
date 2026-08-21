:版本:01
@ECHO OFF
set date0=%date:~5,2%%date:~8,2%
xcopy "%userprofile%\Downloads\软件下载%date0%\7z*.exe" "%userprofile%\Desktop" /r /y >nul 2>nul
CD %userprofile%\Desktop
title %~n0 & color 0a
MODE con: COLS=60 lines=28
ECHO.
if %PROCESSOR_ARCHITECTURE% == AMD64 (
    IF NOT EXIST 7z*-x64.exe ECHO 系统为64位系统，桌面上没有64位安装包，请把“7z*-x64.exe”复制到桌面上并重新操作…… &timeout /t 10 &exit
) ELSE (
    IF NOT EXIST "7z*.exe" ECHO 系统为32位系统，桌面上没有32位安装包，请把“7z*.exe”复制到桌面上并重新操作…… &timeout /t 10 &EXIT
)
REN 7z*.exe 7z.exe
7z.exe /S >NUL
DEL /q 7z*.exe
ECHO 7z已安装……
ECHO.
REM --------------------安装 7z 结束--------------------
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
CALL %~dp07zsettings.bat
ECHO 7z已设置，5秒后自动退出……
ECHO.
timeout /t 5
exit

