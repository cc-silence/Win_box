@echo off
chcp 936 >nul 2>&1
setlocal EnableExtensions DisableDelayedExpansion
color 0a
title %~n0

echo.
echo        清理虚拟机磁盘空间
echo.

set "VBOXMANAGE="
set "VDISKMANAGER="

rem =========================================================
rem 查找 VirtualBox VBoxManage.exe
rem =========================================================

for %%P in (
    "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
    "C:\Program Files (x86)\Oracle\VirtualBox\VBoxManage.exe"
) do (
    if exist "%%~P" (
        set "VBOXMANAGE=%%~P"
        goto :FoundVBox
    )
)

for /f "tokens=2,*" %%A in (
    'reg query "HKLM\SOFTWARE\Oracle\VirtualBox" /v InstallDir 2^>nul ^| find /i "InstallDir"'
) do (
    if exist "%%BVBoxManage.exe" set "VBOXMANAGE=%%BVBoxManage.exe"
)

:FoundVBox

rem =========================================================
rem 查找 VMware vmware-vdiskmanager.exe
rem =========================================================

for %%P in (
    "C:\Program Files\VMware\VMware Workstation\vmware-vdiskmanager.exe"
    "C:\Program Files (x86)\VMware\VMware Workstation\vmware-vdiskmanager.exe"
    "C:\Program Files\VMware\VMware Workstation Pro\vmware-vdiskmanager.exe"
    "C:\Program Files (x86)\VMware\VMware Workstation Pro\vmware-vdiskmanager.exe"
) do (
    if exist "%%~P" (
        set "VDISKMANAGER=%%~P"
        goto :FoundVMware
    )
)

rem 从常见注册表位置查找 VMware 安装目录
for %%K in (
    "HKLM\SOFTWARE\VMware, Inc.\VMware Workstation"
    "HKLM\SOFTWARE\WOW6432Node\VMware, Inc.\VMware Workstation"
    "HKLM\SOFTWARE\VMware, Inc.\VMware Workstation Pro"
    "HKLM\SOFTWARE\WOW6432Node\VMware, Inc.\VMware Workstation Pro"
) do (
    for /f "tokens=2,*" %%A in (
        'reg query %%K /v InstallPath 2^>nul ^| find /i "InstallPath"'
    ) do (
        if exist "%%Bvmware-vdiskmanager.exe" (
            set "VDISKMANAGER=%%Bvmware-vdiskmanager.exe"
            goto :FoundVMware
        )
    )
)

rem 从 VMware 主程序的位置推断安装目录
for /f "tokens=2,*" %%A in (
    'reg query "HKCR\Applications\vmware.exe\shell\open\command" /ve 2^>nul'
) do (
    set "VMWARE_COMMAND=%%B"
)

if defined VMWARE_COMMAND (
    for /f "delims=" %%P in ("%VMWARE_COMMAND%") do (
        set "VMWARE_COMMAND=%%~P"
    )
)

:FoundVMware

echo.
if defined VBOXMANAGE (
    echo 已找到 VirtualBox:
    echo %VBOXMANAGE%
) else (
    echo 未找到 VirtualBox，无法处理 VDI 文件。
)

echo.
if defined VDISKMANAGER (
    echo 已找到 VMware 磁盘工具:
    echo %VDISKMANAGER%
) else (
    echo 未找到 vmware-vdiskmanager.exe。
    echo.
    echo 请确认 VMware 安装目录中确实存在：
    echo vmware-vdiskmanager.exe
)

:begin
echo.
echo.
echo   如果不进行虚拟机磁盘压缩，请直接关闭此窗口。
echo.
set "DISK="

set /p "DISK=   请将要压缩的 vdi/vmdk 文件拖到本窗口后按回车键: "

rem 去除拖拽路径两端可能存在的引号
set "DISK=%DISK:"=%"

if not exist "%DISK%" (
    echo.
    echo 文件不存在或路径错误。
    pause
    cls
    goto :begin
)

if /i "%DISK:~-4%"==".vdi" goto :CompressVDI
if /i "%DISK:~-5%"==".vmdk" goto :CompressVMDK

echo.
echo 选择的文件格式不正确，只支持 .vdi 或 .vmdk。
pause
cls
goto :begin

:CompressVDI
if not defined VBOXMANAGE (
    echo.
    echo 未发现 VirtualBox 的 VBoxManage.exe。
    pause
    cls
    goto :begin
)

echo.
echo 正在压缩 VDI，请等待完成……
echo.

"%VBOXMANAGE%" modifymedium "%DISK%" --compact

echo.
if errorlevel 1 (
    echo VDI 压缩失败。
) else (
    echo VDI 压缩已完成。
)

pause
cls
goto :begin

:CompressVMDK
if not defined VDISKMANAGER (
    echo.
    echo 未发现 VMware 的 vmware-vdiskmanager.exe。
    echo.
    echo 请手动检查 VMware 安装目录。
    pause
    cls
    goto :begin
)

echo.
echo 正在压缩 VMDK，请等待完成……
echo.

"%VDISKMANAGER%" -k "%DISK%"

echo.
if errorlevel 1 (
    echo VMDK 压缩失败。
) else (
    echo VMDK 压缩已完成。
)

pause
cls
goto :begin
