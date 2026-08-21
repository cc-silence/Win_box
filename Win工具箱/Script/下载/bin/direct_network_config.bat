@echo off
chcp 936 >nul

:: 作用：读取直连页面的唯一网络配置，供下载脚本决定使用直连还是代理。
:: 调用：无需参数；使用 call 调用本脚本后，读取本脚本设置的环境变量。
:: 返回：0 表示配置有效，2 表示配置错误或地址、端口无效。
:: 注意：清除当前进程继承的代理环境变量，避免系统代理影响直连下载。

set "DIRECT_PAGE_NETWORK_MODE="
set "DIRECT_PAGE_PROXY_URL="
set "http_proxy="
set "https_proxy="
set "HTTP_PROXY="
set "HTTPS_PROXY="
set "all_proxy="
set "ALL_PROXY="
set "no_proxy="
set "NO_PROXY="
set "proxyEnabled="
set "proxyEndpoint="
set "proxyHost="
set "proxyPort="
set "proxyExtra="
set "proxyPortNumber="
set "NETWORK_CONFIG=%~dp0config-NW.ini"

if exist "%NETWORK_CONFIG%" (
    for /f "usebackq tokens=1* delims==" %%A in ("%NETWORK_CONFIG%") do (
        if /i "%%~A"=="proxyEnabled" set "proxyEnabled=%%~B"
        if /i "%%~A"=="http" set "proxyEndpoint=%%~B"
    )
)

:: 兼容旧配置：没有 proxyEnabled 时，根据 http 配置判断是否启用代理。
if not defined proxyEnabled (
    if defined proxyEndpoint (set "proxyEnabled=true") else set "proxyEnabled=false"
)

if /i "%proxyEnabled%"=="false" goto :direct
if /i not "%proxyEnabled%"=="true" goto :invalid
if not defined proxyEndpoint goto :invalid

for /f "tokens=1-3 delims=:" %%A in ("%proxyEndpoint%") do (
    set "proxyHost=%%~A"
    set "proxyPort=%%~B"
    set "proxyExtra=%%~C"
)
if not defined proxyHost goto :invalid
if not defined proxyPort goto :invalid
if defined proxyExtra goto :invalid
echo(%proxyHost%| findstr /r /x "[0-9][0-9.]*" >nul || goto :invalid
echo(%proxyPort%| findstr /r /x "[0-9][0-9]*" >nul || goto :invalid
:: Use the validated proxy port directly; the previous formula changed 1081 to 11081.
set /a proxyPortNumber=%proxyPort% >nul 2>nul
if not defined proxyPortNumber goto :invalid
if %proxyPortNumber% LEQ 0 goto :invalid
if %proxyPortNumber% GTR 65535 goto :invalid

set "DIRECT_PAGE_NETWORK_MODE=proxy"
set "DIRECT_PAGE_PROXY_URL=http://%proxyHost%:%proxyPortNumber%"
set "http_proxy=%DIRECT_PAGE_PROXY_URL%"
set "https_proxy=%DIRECT_PAGE_PROXY_URL%"
set "HTTP_PROXY=%DIRECT_PAGE_PROXY_URL%"
set "HTTPS_PROXY=%DIRECT_PAGE_PROXY_URL%"
echo 当前网络：代理 %proxyHost%:%proxyPortNumber%
exit /b 0

:direct
set "DIRECT_PAGE_NETWORK_MODE=direct"
echo 当前网络：直连
exit /b 0

:invalid
echo 代理配置无效
exit /b 2