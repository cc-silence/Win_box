:版本:01
@ECHO OFF
chcp 936 >nul
if /i "%~1"=="--self-test" (
    if not exist "%~f0" (
        echo SELF_TEST_FAILED: 找不到脚本文件。
        exit /b 1
    )
    echo SELF_TEST_OK
    exit /b 0
)

title %~n0 & color 0a
MODE con: COLS=60 lines=28
CD /d "%userprofile%\Desktop"
if errorlevel 1 (
    echo 无法进入桌面目录：%userprofile%\Desktop
    echo 请检查目录是否存在以及当前用户是否有访问权限。
    pause
    exit /b 1
)

set "SevenZip=C:\Program Files\7-Zip\7z.exe"
if not exist "%SevenZip%" (
    echo 未找到 7-Zip：%SevenZip%
    echo 请安装 7-Zip 后重新运行更新。
    pause
    exit /b 1
)
"%SevenZip%" >nul 2>nul
if errorlevel 1 (
    echo 7-Zip 无法执行：%SevenZip%
    echo 请修复或重新安装 7-Zip 后再试。
    pause
    exit /b 1
)

call :AcquirePackage
set "AcquireResult=%errorlevel%"
if "%AcquireResult%"=="2" (
    echo 无法将 Naive 更新包复制到桌面。
    echo 更新包已保留，请检查桌面目录权限后重试。
    pause
    exit /b 1
)
if not defined Package (
    echo 没有检测到非空的 naiveproxy ZIP 更新包。
    echo 请先将 naiveproxy*.zip 复制到桌面后再运行。
    pause
    exit /b 1
)

"%SevenZip%" t "%Package%" >nul 2>nul
if errorlevel 1 (
    echo Naive 更新包损坏或无法读取：%Package%
    echo 更新尚未开始，ZIP 已保留，请重新下载后再试。
    pause
    exit /b 1
)
"%SevenZip%" e -so -r "%Package%" naive.exe >nul 2>nul
if errorlevel 1 (
    echo 更新包中未找到可读取的 naive.exe：%Package%
    echo 更新尚未开始，ZIP 已保留，请检查更新包内容。
    pause
    exit /b 1
)

echo.
echo 正在更新 Naive，请稍候...
set "Process=naive.exe"
call :WaitForProcess

set "NaiveTarget=C:\software\naive"
set "ConfigBackup="
if not exist "%NaiveTarget%\config.json" goto ConfigBackupComplete
set "ConfigBackup=%TEMP%\WinToolbox-naive-config-%RANDOM%-%RANDOM%.json"
copy /y "%NaiveTarget%\config.json" "%ConfigBackup%" >nul
if errorlevel 1 (
    echo 无法备份配置文件：%NaiveTarget%\config.json
    echo 未修改安装目录，请检查临时目录权限后重试。
    pause
    exit /b 1
)
if not exist "%ConfigBackup%" (
    echo 配置备份文件未生成：%ConfigBackup%
    echo 未修改安装目录，请检查临时目录权限后重试。
    pause
    exit /b 1
)
fc /b "%NaiveTarget%\config.json" "%ConfigBackup%" >nul
if errorlevel 1 (
    echo 配置备份校验失败：%ConfigBackup%
    echo 未修改安装目录，请保留现场并检查磁盘状态。
    pause
    exit /b 1
)
:ConfigBackupComplete

if not exist "%NaiveTarget%" md "%NaiveTarget%" >nul 2>nul
if not exist "%NaiveTarget%" (
    echo 无法创建 Naive 安装目录：%NaiveTarget%
    if defined ConfigBackup echo 配置备份已保留：%ConfigBackup%
    pause
    exit /b 1
)
"%SevenZip%" e -y "%Package%" -o"%NaiveTarget%" -r >nul
if errorlevel 1 (
    echo 解压到 Naive 安装目录失败：%NaiveTarget%
    if defined ConfigBackup echo 配置备份已保留：%ConfigBackup%
    echo ZIP 已保留：%Package%
    pause
    exit /b 1
)
if not exist "%NaiveTarget%\naive.exe" (
    echo 更新后未找到 naive.exe：%NaiveTarget%\naive.exe
    if defined ConfigBackup echo 配置备份已保留：%ConfigBackup%
    echo ZIP 已保留：%Package%
    pause
    exit /b 1
)
if defined ConfigBackup (
    copy /y "%ConfigBackup%" "%NaiveTarget%\config.json" >nul
    if errorlevel 1 (
        echo 无法恢复原配置：%NaiveTarget%\config.json
        echo 配置备份已保留：%ConfigBackup%
        echo ZIP 已保留：%Package%
        pause
        exit /b 1
    )
    fc /b "%ConfigBackup%" "%NaiveTarget%\config.json" >nul
    if errorlevel 1 (
        echo 原配置恢复校验失败：%NaiveTarget%\config.json
        echo 配置备份已保留：%ConfigBackup%
        echo ZIP 已保留：%Package%
        pause
        exit /b 1
    )
    del /q "%ConfigBackup%" >nul 2>nul
)

if exist "C:\software\v2rayN" (
    if not exist "C:\software\v2rayN\bin\naiveproxy" md "C:\software\v2rayN\bin\naiveproxy" >nul 2>nul
    if not exist "C:\software\v2rayN\bin\naiveproxy" (
        echo 无法创建 v2rayN 的 Naive 目录。
        echo ZIP 已保留：%Package%
        pause
        exit /b 1
    )
    "%SevenZip%" e -y "%Package%" -o"C:\software\v2rayN\bin\naiveproxy" -r >nul
    if errorlevel 1 (
        echo 更新 v2rayN 中的 Naive 内核失败。
        echo ZIP 已保留：%Package%
        pause
        exit /b 1
    )
    if not exist "C:\software\v2rayN\bin\naiveproxy\naive.exe" (
        echo v2rayN 更新后未找到 naive.exe。
        echo ZIP 已保留：%Package%
        pause
        exit /b 1
    )
    echo v2rayN 中的 Naive 内核已更新。
) else (
    echo 没有安装 v2rayN，不更新其中的 Naive 内核。
)

if exist "C:\software\simproxy\simproxy.exe" (
    if not exist "C:\software\simproxy\proxy\naive" md "C:\software\simproxy\proxy\naive" >nul 2>nul
    if not exist "C:\software\simproxy\proxy\naive" (
        echo 无法创建 SimProxy 的 Naive 目录。
        echo ZIP 已保留：%Package%
        pause
        exit /b 1
    )
    "%SevenZip%" e -y "%Package%" -o"C:\software\simproxy\proxy\naive" -r >nul
    if errorlevel 1 (
        echo 更新 SimProxy 中的 Naive 内核失败。
        echo ZIP 已保留：%Package%
        pause
        exit /b 1
    )
    if not exist "C:\software\simproxy\proxy\naive\naive.exe" (
        echo SimProxy 更新后未找到 naive.exe。
        echo ZIP 已保留：%Package%
        pause
        exit /b 1
    )
    echo SimProxy 中的 Naive 内核已更新。
) else (
    echo 没有安装 SimProxy，不更新其中的 Naive 内核。
)

del /q "%Package%" >nul 2>nul
if exist "%Package%" (
    echo 更新已完成，但无法删除桌面更新包：%Package%
    echo 请检查文件是否被占用后手动删除。
    pause
    exit /b 1
)
echo.
echo Naive 更新完成，5 秒后自动退出。
timeout /t 5 /nobreak >nul
exit /b 0

:AcquirePackage
set "Package="
for %%F in ("%CD%\naiveproxy*.zip") do if exist "%%~fF" if %%~zF GTR 0 set "Package=%%~fF"
if defined Package exit /b 0
set "date0=%date:~5,2%%date:~8,2%"
set "SourcePackage="
for %%F in ("%userprofile%\Downloads\软件下载%date0%\naiveproxy*.zip") do if exist "%%~fF" if %%~zF GTR 0 set "SourcePackage=%%~fF"
if not defined SourcePackage exit /b 0
copy /y "%SourcePackage%" "%userprofile%\Desktop\" >nul
if errorlevel 1 exit /b 2
for %%F in ("%CD%\naiveproxy*.zip") do if exist "%%~fF" if %%~zF GTR 0 set "Package=%%~fF"
exit /b 0

:WaitForProcess
:CheckProcess
tasklist /fi "imagename eq %Process%" 2>nul | find /i "%Process%" >nul
if errorlevel 1 exit /b 0
echo 检测到进程 %Process% 正在运行。
echo 请关闭使用 Naive 的软件，然后按任意键重新检查。
pause
goto CheckProcess
