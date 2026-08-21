:版本:01
@ECHO OFF
CD /d %~dp0
ECHO.
if not exist "C:\Program Files\7-Zip\7z.exe" echo 请安装7z软件。 &SET ErrorLevel=1 &timeout /t 5 &exit
"C:\Program Files\7-Zip\7z.exe" t -thash 其它.sha256 -shd. | FINDSTR /i "Error" && ECHO “其它”文件夹内有文件损坏了，需要重新更新Win工具箱 &SET ErrorLevel=1 &timeout /t 5 &exit
ECHO.
if %PROCESSOR_ARCHITECTURE% == AMD64 (
  start /wait sdelete64.exe
  start /wait sidchg64-2.0p.exe
) else (
  start /wait sdelete.exe
  start /wait sidchg-2.0p.exe
)
exit