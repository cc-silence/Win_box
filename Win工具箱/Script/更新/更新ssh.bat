@echo off
chcp 936 >nul
echo SSH 工具没有内置自动安装更新脚本，正在获取最新版下载包。
call "%~dp0..\下载\下载ssh.bat"
exit /b %errorlevel%
