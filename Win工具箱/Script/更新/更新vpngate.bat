@echo off
chcp 936 >nul
echo VPNGate 没有内置自动安装更新脚本，正在获取最新版下载包。
call "%~dp0..\下载\下载vpngate.bat"
exit /b %errorlevel%
