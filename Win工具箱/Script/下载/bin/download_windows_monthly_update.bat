@echo off
chcp 936 >nul
setlocal EnableExtensions EnableDelayedExpansion
set "PRODUCT=%~1"
set "RELEASE=%~2"
set "ARCH=%~3"
set "SCRIPT_DIR=%~dp0..\"
set "RESOLVER=%~dp0resolve_windows_monthly_update.ps1"
set "CURL_PATH=%~dp0curl\curl.exe"
set "DOWNLOADER=%~dp0curl\download_with_progress.ps1"
set "RESULT_FILE=%TEMP%\winbox_patch_%RANDOM%%RANDOM%.txt"
set "http_proxy="

if /i "%~4"=="--self-test" (
    if not exist "%RESOLVER%" (
        echo SELF_TEST_FAILED=缺少月度更新解析器：%RESOLVER%
        exit /b 1
    )
    echo SELF_TEST_OK=%PRODUCT% %RELEASE% %ARCH%
    exit /b 0
)
if not defined PRODUCT goto :usage
if not defined RELEASE goto :usage
if /i not "%ARCH%"=="x64" if /i not "%ARCH%"=="x86" goto :usage
if not exist "%RESOLVER%" goto :missing
if not exist "%CURL_PATH%" goto :missing
if not exist "%DOWNLOADER%" goto :missing

:: 直连页网络开关是唯一代理来源，关闭后不继承系统代理。
call "%~dp0direct_network_config.bat"
if errorlevel 1 goto :network_config_failed
set "http_proxy=%DIRECT_PAGE_PROXY_URL%"

echo 正在从微软获取最新的常规月度累计更新...
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%RESOLVER%" -Product "%PRODUCT%" -Release "%RELEASE%" -Arch "%ARCH%" -CurlPath "%CURL_PATH%" -ProxyUrl "%http_proxy%" > "%RESULT_FILE%" 2>&1
if errorlevel 1 goto :resolve_failed

for /f "usebackq tokens=1-3 delims=|" %%A in ("%RESULT_FILE%") do (
    set "urlPatch=%%A"
    set "patchKb=%%B"
    set "yearMonth=%%C"
)
if not defined urlPatch goto :resolve_failed
if /i not "!urlPatch:~0,8!"=="https://" goto :resolve_failed
for %%I in ("!urlPatch!") do set "patchName=%%~nxI"
if not defined patchName goto :resolve_failed

set "targetDir=%SCRIPT_DIR%%yearMonth%"
set "outputPath=%targetDir%\%patchName%"
if not exist "%targetDir%" md "%targetDir%" >nul 2>nul
if exist "%outputPath%" (
    PowerShell -NoProfile -Command "$sig=Get-AuthenticodeSignature -LiteralPath '%outputPath%'; if ($sig.Status -eq 'Valid') { exit 0 } exit 1" >nul 2>nul
    if not errorlevel 1 (
        echo 已存在数字签名有效的完整文件，无需重复下载：%patchName%
        goto :copy_download
    )
    echo 发现未完成或未验证的同名文件，将从已有位置继续下载。
)

echo KB 编号：%patchKb%
echo 文件名：%patchName%
echo 下载进度和速度将显示在下方。下载中断后再次运行会自动续传。
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%DOWNLOADER%" -CurlPath "%CURL_PATH%" -Url "%urlPatch%" -OutputPath "%outputPath%" -ProxyUrl "%http_proxy%"
if errorlevel 1 goto :download_failed

PowerShell -NoProfile -Command "$sig=Get-AuthenticodeSignature -LiteralPath '%outputPath%'; if ($sig.Status -eq 'Valid') { exit 0 } exit 1"
if errorlevel 1 goto :signature_failed

:copy_download
set "downloadsDir=%USERPROFILE%\Downloads\Windows补丁%yearMonth%"
if not exist "%downloadsDir%" md "%downloadsDir%" >nul 2>nul
xcopy "%outputPath%" "%downloadsDir%\" /f /r /y >nul 2>nul
echo 下载完成，文件已复制到：%downloadsDir%
del "%RESULT_FILE%" >nul 2>nul
pause
exit /b 0

:usage
echo 用法：download_windows_monthly_update.bat ^<Windows 10 或 Windows 11^> ^<版本号^> ^<x64 或 x86^>
exit /b 2

:missing
echo 缺少必要资源，请确认 bin\curl 目录和 bin\resolve_windows_monthly_update.ps1 完整。
goto :failed

:network_config_failed
echo 直连页面的网络配置不可用，未开始下载。
goto :failed

:resolve_failed
echo 未能获取经过验证的常规月度累计更新。
type "%RESULT_FILE%"
goto :failed

:download_failed
echo 下载失败。已保留未完成文件，下次运行会自动续传。
goto :failed

:signature_failed
echo Microsoft 数字签名验证失败。已保留文件，建议删除后重新下载。

:failed
del "%RESULT_FILE%" >nul 2>nul
pause
exit /b 1
