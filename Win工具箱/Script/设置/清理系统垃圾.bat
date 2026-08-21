:版本:1.1
@ECHO OFF
::版本 1.1
REM MODE CON: COLS=80 LINES=36
TITLE 清理系统
COLOR 0A
setlocal enabledelayedexpansion

PUSHD %~dp0%

call :cl

ECHO.
ECHO * * * * * * * * * * * * * * * * * * * * * 
ECHO *                                       *
ECHO *        清理系统用户其它缓存记录       *
ECHO *                                       *
ECHO *      注：这里清理了标准用户，稍后会   *
ECHO *        自动清理管理员用户。           *
ECHO *                                       *
ECHO * * * * * * * * * * * * * * * * * * * * *
set str="%USERPROFILE%\AppData\Local\Temp"
for /f "tokens=* delims=" %%i in ('dir /ad /s /b "%str%"^|sort /r') do (
rd "%%i" /s /q)
del %USERPROFILE%\AppData\Local\Temp\*.* /s /q /f
set str="%USERPROFILE%\AppData\Roaming\Microsoft\Protect"
for /f "tokens=* delims=" %%i in ('dir /ad /s /b "%str%"^|sort /r') do (
rd "%%i" /s /q)
ECHO PC:按任意键继续或1秒后自动继续
TIMEOUT /T 1
ECHO.
ECHO.
ECHO.

:: 检测管理员权限
set file=%temp%\adm.%RANDOM%.vbs
Reg.exe query "HKU\S-1-5-19\Environment" >nul 2>nul || (
	(echo Set UAC = CreateObject("Shell.Application"^) & echo UAC.ShellExecute "%~f0", "%~1", "", "runas", 1)>%file%
	start "" /WAIT %file%
	del %file% >nul 2>&1
rem	goto :eof
	exit
)
ECHO * * * * * * * * * * * * * * * * * *
ECHO *                                 *
ECHO *         已获取管理员权限        *
ECHO *                                 *
ECHO * * * * * * * * * * * * * * * * * *
ECHO.
ECHO * * * * * * * * * * * * * * * * * * * * 
ECHO *              清理五项               *
ECHO *      1、cleanmgr磁盘清理            *
ECHO *      2、清理Prefetch与系统垃圾      *
ECHO *      3、清理系统用户其它缓存记录    *
ECHO *      4、清除Windows日志             *
ECHO *                                     *
ECHO * * * * * * * * * * * * * * * * * * * * 
ECHO. 
ECHO 注意：
ECHO. 
ECHO 弹出的应用程序对话框需手动清理一下,清理后关闭应用程序,以下项目将自动进行……
ECHO. 
ECHO * 清理过程需要一点时间 *
ECHO.
ECHO PC:按任意键开始或1秒后自动进行
ECHO.
TIMEOUT /T 1

ECHO.
ECHO * * * * * * * * * * * * * * * * * *
ECHO *                                 *
ECHO *      1、cleanmgr清理系统垃圾    *
ECHO *                                 *
ECHO * * * * * * * * * * * * * * * * * *
ECHO.
echo 添加所有磁盘清理项开始
rem 添加清理Temporary setup files
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\Active Setup Temp Folders" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理DirectX着色器缓存
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\D3D Shader Cache" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理传递优化文件
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\Delivery Optimization Files" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理诊断数据查看器数据库文件
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\Diagnostic Data Viewer database files" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理已下载的程序文件
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\Downloaded Program Files" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理Internet临时文件
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\Internet Cache Files" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理语言资源文件
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\Language Pack" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理旧的Chkdsk文件
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\Old ChkDsk Files" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理回收站
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\Recycle Bin" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理retailDemo Offilne Content
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\RetailDemo Offline Content" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理设置日志文件
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\Setup Log Files" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理系统错误内存转储文件
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\System error memory dump files" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理系统错误小型内存转储文件
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\System error minidump files" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理临时文件
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\Temporary Files" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理缩略图
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\Thumbnail Cache" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理win更新
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\Update Cleanup" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理用户文件历史记录
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\User file versions" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理Microsoft Defender防病毒程序
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\Windows Defender" /v StateFlags0099 /t reg_dword /d 2 /f
rem 添加清理win错误报告和反馈诊断
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\VolumeCaches\Windows Error Reporting Files" /v StateFlags0099 /t reg_dword /d 2 /f
echo 添加清理项结束
start /wait cleanmgr /sagerun:99
ECHO.
ECHO 清理完成
ECHO.
ECHO.

ECHO.
ECHO * * * * * * * * * * * * * * * * * *
ECHO *                                 *
ECHO *        3、清理系统缓存          *
ECHO *        Appdata/Prefetch         *
ECHO *                                 *
ECHO * * * * * * * * * * * * * * * * * *
ECHO.
pushd %~dp0
echo 正在清除系统垃圾文件，请稍等......
rd /s /Q %appdata%\Local\Temp\
rd /s /q %systemdrive%\$RECYCLE.BIN.OLD0
rd /s /q %systemdrive%\$RECYCLE.BIN.OLD1
start %~dp0clean\mp.bat
start %~dp0clean\old.bat
start %~dp0clean\tmp.bat
start %~dp0clean\bak.bat
start %~dp0clean\chk.bat
start %~dp0clean\gid.bat
del /s /q %systemdrive%\*.log
del /f /s /q %systemdrive%\recycled\*.*
del /f /s /q %windir%\prefetch\*.*
rd /s /q %windir%\temp & md %windir%\temp
rd /s /q %windir%\SoftwareDistribution & md %windir%\SoftwareDistribution
del /f /q %userprofile%\cookies\*.*
del /f /s /q "%userprofile%\Local Settings\Temporary Internet Files\*.*"
del /f /s /q "%userprofile%\Local Settings\Temp\*.*"
del /f /s /q "%userprofile%\recent\*.*"
ECHO 清理完成
ECHO.
ECHO.

ECHO.
ECHO * * * * * * * * * * * * * * * * * * * * * 
ECHO *                                       *
ECHO *      4、清理系统用户其它缓存记录      *
ECHO *                                       *
ECHO *      把弹出的文件夹里的内容删除掉,删不*
ECHO * 掉的跳过即可。                        *
ECHO *                                       *
ECHO *      注：这里清理了管理员用户         *
ECHO *                                       *
ECHO * * * * * * * * * * * * * * * * * * * * *
set str="%USERPROFILE%\AppData\Local\Temp"
rd /s /q %str% & md %str%
del %USERPROFILE%\AppData\Local\Temp\*.* /s /q /f
set str="%USERPROFILE%\AppData\Roaming\Microsoft\Protect"
for /f "tokens=* delims=" %%i in ('dir /ad /s /b "%str%"^|sort /r') do (
rd "%%i" /s /q)
ECHO PC:按任意键继续或2秒后自动继续
TIMEOUT /T 2
ECHO.
ECHO.
ECHO.

ECHO.
ECHO * * * * * * * * * * * * * * * * * *
ECHO *                                 *
ECHO *       5、清除Windows日志        *
ECHO *                                 *
ECHO * * * * * * * * * * * * * * * * * *
ECHO.
for /f "tokens=*" %%i in ('wevtutil el') do (
	wevtutil cl "%%i" >nul 2>nul && echo 清理日志 "%%i" 完成
)
ECHO 清理完成
ECHO.
ECHO 按任意键退出或等10秒后自动退出
rd /s /q %~dp0clean >nul
TIMEOUT /T 10

:cl
(
echo -----BEGIN CERTIFICATE-----
echo N3q8ryccAAQWx/pRSwEAAAAAAAAjAAAAAAAAACCVJgngAkkAiV0AMpjJT4r/87DB
echo U62TsKKMzMImnVvcRKbgedv9cFGz71UcCMV0l201OEJVvEhriUepkcEvnGoEs+IT
echo ypqwLHYiMvP5Jc0ickRB2atzdbUOCKgQIb7WZ8qngHhLIBJG9S7AwLIr3KptbMyc
echo xTZuXQAPW21eCpglIKoFKI4wKAVnQNnBlUS/lYp72GAAAACBMweuD9UwB+FWbCkf
echo SB2atbdismV/AxLEMRwDhzA0RzgAjaYtIaxb3nPWWBLtEXoxgh7Xtf8JwMc+EQsW
echo EkDxeCiKnSF7u7QFryCOnOm3LJlLM2B9zI0gUm1FZhXS6OYw4shqjlWxcag1qco3
echo PY8i0XO9KEA5HsFOoky1TKqvoT27Dq5UTnfaL3dK3h3cQCKNq5nuI4atOphVue06
echo 9k3JaAExAi9962SbVrsXy+h7tv7lOTp7SBbdFwaAkQEJgLoABwsBAAEjAwEBBV0A
echo EAAADIFiCgEYR2J4AAA=
echo -----END CERTIFICATE-----
)>>"clean.b64"
certutil -decode clean.b64 clean.7z >nul
"C:\Program Files\7-Zip\7z.exe" x -y clean.7z -O"%~dp0" >nul
del /f /q "clean.b64" >nul
del /f /q "clean.7z" >nul
exit /b