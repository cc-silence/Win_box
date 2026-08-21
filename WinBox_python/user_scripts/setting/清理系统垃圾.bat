@echo off
chcp 936 >nul 2>&1
setlocal EnableExtensions DisableDelayedExpansion

rem 只清理 Windows 和当前用户的临时目录，以及 Windows 更新下载缓存。
rem 不会删除 AppData\Roaming、Microsoft\Protect、软件配置、注册表或全盘文件。
rem 正在被程序占用的文件会保留，避免影响正在运行的软件。

echo.
echo 正在清理临时文件。请先关闭不需要的程序。
echo.

call :clean_directory "%TEMP%" "当前用户临时目录"

if /i not "%LOCALAPPDATA%\Temp"=="%TEMP%" (
    call :clean_directory "%LOCALAPPDATA%\Temp" "本地应用临时目录"
)

call :clean_directory "%WINDIR%\Temp" "Windows 临时目录"
call :clean_update_download_cache

echo.
echo 清理完成。未能删除的文件通常正在被程序占用，可在重启后再次运行。
exit /b 0

:clean_update_download_cache
rem 只清理 Windows Update 的已下载更新包，不删除更新数据库和服务配置。
rem 若服务原本在运行，清理后必须恢复，避免改变用户原有服务状态。
set "UPDATE_DOWNLOAD_DIR=%WINDIR%\SoftwareDistribution\Download"
set "WUAUSERV_WAS_RUNNING="

sc query wuauserv 2>nul | findstr /r /c:"STATE *: *4" >nul && set "WUAUSERV_WAS_RUNNING=1"
if defined WUAUSERV_WAS_RUNNING (
    echo 正在暂时停止 Windows Update 服务...
    net stop wuauserv >nul 2>&1
    if errorlevel 1 (
        echo 无法停止 Windows Update 服务，跳过更新下载缓存。
        exit /b 0
    )
)

call :clean_directory "%UPDATE_DOWNLOAD_DIR%" "Windows 更新下载缓存"

if defined WUAUSERV_WAS_RUNNING (
    echo 正在恢复 Windows Update 服务...
    net start wuauserv >nul 2>&1
)
exit /b 0

:clean_directory
rem 参数：%~1 是已限定的目录；%~2 是界面显示名称。
rem 只删除目录内的文件和子目录，绝不删除目录本身。
set "TARGET_DIR=%~1"
set "TARGET_NAME=%~2"

if not exist "%TARGET_DIR%\" (
    echo 跳过不存在的目录：%TARGET_NAME%
    exit /b 0
)

echo 清理：%TARGET_NAME%

for /f "delims=" %%F in ('dir /b /a-d "%TARGET_DIR%" 2^>nul') do (
    del /f /q "%TARGET_DIR%\%%F" >nul 2>&1
)

for /f "delims=" %%D in ('dir /b /ad "%TARGET_DIR%" 2^>nul') do (
    rd /s /q "%TARGET_DIR%\%%D" >nul 2>&1
)

exit /b 0
