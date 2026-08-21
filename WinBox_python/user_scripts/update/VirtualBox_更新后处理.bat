@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion

rem VirtualBox 更新后处理脚本：卸载旧扩展包，安装新扩展包，清理 Host-Only 虚拟网卡
rem 由 WinBox 更新管线调用，参数约定：
rem   %1 下载文件路径（包含安装用的 exe）
rem   %2 安装目录
rem   %3 目标目录
rem   %4 软件名称
rem
rem 下载的文件（exe + extpack）在同一目录，通过 %~dp1 定位扩展包。

set "DOWNLOAD_FILE=%~1"
set "INSTALL_DIR=%~2"
set "SOFTWARE_NAME=%~4"

echo.
echo [%SOFTWARE_NAME%] 更新后处理
echo 下载文件：%DOWNLOAD_FILE%
echo 安装目录：%INSTALL_DIR%

rem --- 1. 查找扩展包文件（兼容新旧两种命名） ---
set "EXTPACK_DIR=%~dp1"
set "EXTPACK_FILE="
set "EXTPACK_NEW_NAME=Oracle_VirtualBox_Extension_Pack"
set "EXTPACK_OLD_NAME=Oracle_VM_VirtualBox_Extension_Pack"

rem 优先匹配新命名
for %%f in ("%EXTPACK_DIR%%EXTPACK_NEW_NAME%-*.vbox-extpack") do (
    set "EXTPACK_FILE=%%f"
)
rem 没找到则匹配旧命名
if not defined EXTPACK_FILE (
    for %%f in ("%EXTPACK_DIR%%EXTPACK_OLD_NAME%-*.vbox-extpack") do (
        set "EXTPACK_FILE=%%f"
    )
)

if not defined EXTPACK_FILE (
    echo 未找到扩展包文件，跳过扩展包安装
    goto :cleanup_hostonly
)

rem --- 2. 定位 VBoxManage ---
set "VBOXMANAGE="
if defined INSTALL_DIR if exist "%INSTALL_DIR%\VBoxManage.exe" set "VBOXMANAGE=%INSTALL_DIR%\VBoxManage.exe"
if not defined VBOXMANAGE if exist "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe" set "VBOXMANAGE=C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
if not defined VBOXMANAGE if exist "C:\Program Files (x86)\Oracle\VirtualBox\VBoxManage.exe" set "VBOXMANAGE=C:\Program Files (x86)\Oracle\VirtualBox\VBoxManage.exe"
if not defined VBOXMANAGE where VBoxManage.exe >nul 2>&1 && set "VBOXMANAGE=VBoxManage.exe"

if not defined VBOXMANAGE (
    echo 未找到 VBoxManage，无法处理扩展包
    echo 请确认 VirtualBox 已正确安装
    goto :cleanup_hostonly
)

rem --- 3. 卸载旧扩展包（VBoxManage 需要显示名，不是目录名） ---
rem 目录名用下划线：Oracle_VirtualBox_Extension_Pack
rem 显示名用空格：Oracle VirtualBox Extension Pack
set "UNINSTALL_NAME="
if exist "C:\Program Files\Oracle\VirtualBox\ExtensionPacks\%EXTPACK_NEW_NAME%" set "UNINSTALL_NAME=Oracle VirtualBox Extension Pack"
if exist "C:\Program Files\Oracle\VirtualBox\ExtensionPacks\%EXTPACK_OLD_NAME%" set "UNINSTALL_NAME=Oracle VM VirtualBox Extension Pack"

if defined UNINSTALL_NAME (
    echo 正在卸载旧扩展包：%UNINSTALL_NAME%
    "%VBOXMANAGE%" extpack uninstall "%UNINSTALL_NAME%"
    if errorlevel 1 (
        echo 扩展包卸载失败，继续尝试安装新版本
    ) else (
        echo 旧扩展包已卸载
    )
) else (
    echo 未检测到已安装的扩展包，直接安装新版本
)

rem --- 4. 安装新扩展包 ---
echo 正在安装扩展包：%EXTPACK_FILE%
echo Y | "%VBOXMANAGE%" extpack install "%EXTPACK_FILE%"
if errorlevel 1 (
    echo 扩展包安装失败，请手动安装：%EXTPACK_FILE%
) else (
    echo 扩展包安装成功
)

:cleanup_hostonly
rem --- 5. 清理 Host-Only 虚拟网卡（防止升级后无法识别的接口残留） ---
if not defined VBOXMANAGE goto :done

set "HOSTONLY_COUNT=0"
set "VBOX_HOSTONLY_TMP=%TEMP%\vbox_hostonly_%RANDOM%.txt"
"%VBOXMANAGE%" list hostonlyifs 2>nul | findstr /c:"Name:" > "%VBOX_HOSTONLY_TMP%"

for /f "usebackq delims=" %%i in ("%VBOX_HOSTONLY_TMP%") do (
    set /a HOSTONLY_COUNT+=1
)

if "%HOSTONLY_COUNT%"=="0" (
    del "%VBOX_HOSTONLY_TMP%" 2>nul
    goto :done
)

echo 检测到 %HOSTONLY_COUNT% 个 Host-Only 虚拟网卡，正在清理...
for /f "usebackq tokens=2 delims=:" %%i in ("%VBOX_HOSTONLY_TMP%") do (
    set "IF_NAME=%%i"
    set "IF_NAME=!IF_NAME: =!"
    if defined IF_NAME (
        echo 删除 Host-Only 虚拟网卡：!IF_NAME!
        "%VBOXMANAGE%" hostonlyif remove "!IF_NAME!" >nul 2>&1
    )
)
del "%VBOX_HOSTONLY_TMP%" 2>nul

:done
echo.
echo [%SOFTWARE_NAME%] 更新完成。
exit /b 0
