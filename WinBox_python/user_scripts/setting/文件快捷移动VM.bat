@echo off
chcp 936 >nul 2>&1

@echo off
MODE con: COLS=28 lines=7
title VMware

::动态颜色&标题
set T=%time:~,2%
if /i "%T%"==" 6" goto setmorning
if /i "%T%"==" 7" goto setmorning
if /i "%T%"==" 8" goto setmorning
if /i "%T%"==" 9" goto setmorning
if /i "%T%"=="10" goto setmorning
if /i "%T%"=="11" goto setmorning
if /i "%T%"=="12" goto setmorning
if /i "%T%"=="13" goto setafternoon
if /i "%T%"=="14" goto setafternoon
if /i "%T%"=="15" goto setafternoon
if /i "%T%"=="16" goto setafternoon
if /i "%T%"=="17" goto setafternoon
if /i "%T%"=="18" goto setafternoon
if /i "%T%"=="19" goto setevening
if /i "%T%"=="20" goto setevening
if /i "%T%"=="21" goto setevening
if /i "%T%"=="22" goto setevening
if /i "%T%"=="23" goto setevening

:setmorning
color A
goto zhengwen

:setafternoon
color E
goto zhengwen

:setevening
color D
goto zhengwen

::颜色表
::0=黑色  4=红色  8=灰色  C=淡红色 
::1=蓝色  5=紫色  9=淡蓝色  D=淡紫色 
::2=绿色  6=黄色  A=淡绿色  E=淡黄色 
::3=湖蓝色  7=白色  B=淡浅绿色  F=亮白色 

:zhengwen
:0
echo %date%
set date0=%date:~5,2%%date:~8,2%
cls
echo.
	echo  1、移動到共享  2、挂载共享
echo.
	echo  3、卸载共享    4、关机
echo.
:00
set choice=
set /p choice= 请选择：

if /i "%choice%"=="1" goto 1
if /i "%choice%"=="2" goto 2
if /i "%choice%"=="3" goto 3
if /i "%choice%"=="4" goto 4


::虚机“Ashare”文件夹里的东西全部复制到主机（自动挂载并卸载）
:1
pushd \\vmware-host\Shared Folders\
md %USERPROFILE%\Downloads\beifen >nul
copy /y %USERPROFILE%\Downloads\* Z:\共享\
move "%USERPROFILE%\Downloads\*" "%USERPROFILE%\Downloads\beifen"
rd /s /q %USERPROFILE%\Downloads\beifen >nul
if exist %USERPROFILE%\Downloads\软件下载%date0% (
md Z:\共享\软件下载%date0% >nul
xcopy "%userprofile%\Downloads\软件下载%date0%\*.*" "Z:\共享\软件下载%date0%" /s /r /y >nul)
net use Z: /delete
goto 0

:2
pushd \\vmware-host\Shared Folders\
start Z:\
goto 0


:3
net use Z: /delete
goto 0

:4
start shutdown -s -t 00
goto 0
