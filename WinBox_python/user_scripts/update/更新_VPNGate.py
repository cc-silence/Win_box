"""VPN Gate 客户端更新脚本。

VPN Gate 的 ZIP 包内含官方安装器 EXE。之前尝试绕过官方安装器，
手动解压并注册服务；这种方式能启动服务和 GUI，但会漏掉官方安装器
处理虚拟网卡驱动和卸载记录的步骤，最终导致 NicCreate 失败。

本脚本使用自动部署流程：
  1. 先备份用户已有的 SoftEther 配置。
  2. 清理旧服务和程序文件，但不删除虚拟网卡。
  3. 从官方安装器资源中解出程序文件并部署。
  4. 还原用户配置，再注册并启动服务。

注意：VPN Gate 往往在更新前已经可用，更新脚本必须保留用户配置，尤其是
CommonProxySetting、账号、虚拟网卡绑定等状态，不能因为更新把软件变成不可用。

参数：
  sys.argv[1] = 下载包路径（.zip 文件）
"""

import json
import base64
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path
from diagnostic_paths import diagnostic_log_path


CUSTOM_TARGET_DIR = r"C:\software\VPN Gate"
CUSTOM_UNINSTALL_KEY = r"HKLM\Software\Microsoft\Windows\CurrentVersion\Uninstall\VPN Gate"
OFFICIAL_TARGET_DIR = r"C:\software\SoftEther VPN Client"
OFFICIAL_UNINSTALL_KEY = r"HKLM\Software\Microsoft\Windows\CurrentVersion\Uninstall\softether_sevpnclient"
LOG_PATH = diagnostic_log_path(None, "VPNGate_update.log")

INSTALLER_FILES = [
    ("VPNCLIENT_X64.EXE", "vpnclient_x64.exe"),
    ("VPNCMGR_X64.EXE", "vpngate-client.exe"),
    ("VPNCMGR_X64.EXE", "vpncmgr_x64.exe"),
    ("VPNCMD_X64.EXE", "vpncmd_x64.exe"),
    ("VPNCLIENT.EXE", "vpnclient.exe"),
    ("VPNCMGR.EXE", "vpncmgr.exe"),
    ("VPNCMD.EXE", "vpncmd.exe"),
    ("VPNINSTALL.EXE", "vpninstall.exe"),
    ("VPNSETUP_X64.EXE", "vpnsetup_x64.exe"),
    ("VPNWEB.CAB", "vpnweb.cab"),
    ("RAW_HAMCORE.SE2", "hamcore.se2"),
    ("INSTALL_SRC.DAT", "install_src.dat"),
]

ZIP_PLUGIN_FILES = [
    "VpnGatePlugin_x64.dll",
    "VpnGatePlugin_x86.dll",
    "VPNGate.db",
    "VPNGate.dat",
    "License.txt",
    "xmlrpc.config",
]

PRESERVE_CONFIG_FILES = [
    "vpn_client.config",
    "vpn_gate_relay.config",
    "lang.config",
]


def log(message):
    """同时写控制台和临时日志，便于 WinBox 只显示退出码时排查。"""
    print(message, flush=True)
    try:
        Path(LOG_PATH).parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(message + "\n")
    except OSError:
        pass

# VPN Gate/SoftEther Neo6 虚拟网卡驱动签名链所需的 Microsoft 证书。
# 这些是公开证书，不包含私钥；用于补齐 LocalMachine 证书库，避免系统缺证书
# 时驱动安装出现 0x800b0109 / 0x800b010a / 0xE0000247。
MICROSOFT_ROOT_CA_2010_B64 = """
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
"""

MICROSOFT_THIRD_PARTY_COMPONENT_CA_2012_B64 = """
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
"""


def extract_zip_package(zip_path, extract_dir):
    """完整解压 VPN Gate ZIP，返回安装器 EXE 路径。"""
    with zipfile.ZipFile(zip_path, "r") as zf:
        exe_names = [n for n in zf.namelist() if n.lower().endswith(".exe")]
        if not exe_names:
            return None
        zf.extractall(extract_dir)
        installer_name = exe_names[0]
        return os.path.join(extract_dir, installer_name)


def find_7z():
    """查找 7z.exe；优先使用 WinBox 随包工具。"""
    bundled_7z = Path(__file__).resolve().parents[2] / "bin" / "7zip" / "7z.exe"
    candidates = [
        str(bundled_7z),
        shutil.which("7z"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def decompress_embedded_resource(path):
    """解压 SoftEther 安装器资源中的 4 字节大小头 + zlib 数据。"""
    with open(path, "rb") as f:
        packed = f.read()
    expected_size = struct.unpack_from(">I", packed, 0)[0]
    data = zlib.decompress(packed[4:])
    if len(data) != expected_size:
        print(f"  警告：{os.path.basename(path)} 解压大小不匹配", flush=True)
    if data[:2] != b"MZ":
        raise RuntimeError(f"{os.path.basename(path)} 解压后不是有效 EXE")
    return data


def backup_user_configs(work_dir):
    """备份用户已有 VPN Gate / SoftEther 配置文件。

    参数：
        work_dir: 本次更新使用的临时目录。
    返回：
        备份目录路径；如果没有可备份文件，也返回已创建的空目录。
    副作用：
        复制当前安装目录中的配置文件到临时目录，不修改原配置。

    设计原因：VPN Gate 通常是已可用的软件，更新只应替换程序文件，不能丢失
    用户已经配置好的代理、连接账号、虚拟网卡绑定等状态。这些状态主要保存在
    vpn_client.config 和 vpn_gate_relay.config 中。
    """
    backup_dir = os.path.join(work_dir, "preserved_user_config")
    os.makedirs(backup_dir, exist_ok=True)
    for name in PRESERVE_CONFIG_FILES:
        src = os.path.join(OFFICIAL_TARGET_DIR, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(backup_dir, name))
            log(f"  已备份用户配置：{name}")
    return backup_dir


def restore_user_configs(backup_dir):
    """还原更新前备份的用户配置文件。

    参数：
        backup_dir: backup_user_configs 返回的备份目录。
    返回：
        无返回值。
    副作用：
        把备份配置复制回安装目录，会覆盖新包中的默认配置文件。

    调用限制：必须在启动 SEVPNCLIENT 服务之前执行，否则服务可能先加载默认配置，
    后续直接写文件又会被运行中的服务覆盖。
    """
    if not backup_dir or not os.path.isdir(backup_dir):
        return
    os.makedirs(OFFICIAL_TARGET_DIR, exist_ok=True)
    for name in PRESERVE_CONFIG_FILES:
        src = os.path.join(backup_dir, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(OFFICIAL_TARGET_DIR, name))
            log(f"  已还原用户配置：{name}")


def cleanup_virtual_adapters(target_dir):
    """删除 SoftEther 创建的所有虚拟网卡，并移除 PnP 设备。

    先通过 vpncmd NicList 获取所有虚拟网卡名，逐个 NicDelete；
    再用 pnputil 强制卸载所有 VPN Client Adapter / Neo6 设备。
    注意：subprocess.run 返回的 stdout 可能为 None（如进程被拦截），调用处加保护。
    """
    vpncmd = os.path.join(target_dir, "vpncmd_x64.exe")
    if os.path.isfile(vpncmd):
        list_result = subprocess.run(
            [vpncmd, "localhost", "/CLIENT", "/CMD", "NicList"],
            capture_output=True, text=True, errors='replace', timeout=30,
        )
        stdout = list_result.stdout or ""
        for line in stdout.splitlines():
            if line.startswith("|") and line.count("|") >= 2:
                parts = [p.strip() for p in line.split("|") if p.strip()]
                if parts:
                    nic_name = parts[0]
                    if nic_name and nic_name not in ("Virtual Network Adapter Name",):
                        subprocess.run(
                            [vpncmd, "localhost", "/CLIENT", "/CMD", "NicDelete", nic_name],
                            capture_output=True, text=True, errors='replace', timeout=30,
                        )

    enum_result = subprocess.run(
        ["pnputil", "/enum-devices", "/class", "Net"],
        capture_output=True, text=True, errors='replace', timeout=30,
    )
    instance_ids = []
    stdout = enum_result.stdout or ""
    for line in stdout.splitlines():
        if line.strip().startswith("Instance ID:"):
            inst = line.split(":", 1)[1].strip()
            if "VPN" in inst or "Neo6" in inst or "SOFTETHER" in inst.upper():
                instance_ids.append(inst)
    for inst_id in instance_ids:
        subprocess.run(["pnputil", "/remove-device", inst_id],
                       capture_output=True, text=True, errors='replace', timeout=30)


def cleanup_previous_install():
    """清理旧的官方安装和 WinBox 自定义部署，避免服务名和文件占用冲突。

    更新流程只停止进程、删除服务和替换程序文件，不删除虚拟网卡。
    虚拟网卡属于用户运行状态，卸载时才清理；更新时删除会让已可用的 VPN 变成不可用。
    """
    for process_name in ("vpngate-client.exe", "vpncmgr_x64.exe", "vpnclient_x64.exe", "vpnclient.exe"):
        subprocess.run(["taskkill", "/f", "/im", process_name],
                       capture_output=True, text=True, errors='replace', timeout=15)

    subprocess.run(["sc.exe", "stop", "SEVPNCLIENT"],
                   capture_output=True, text=True, errors='replace', timeout=30)
    subprocess.run(["sc.exe", "delete", "SEVPNCLIENT"],
                   capture_output=True, text=True, errors='replace', timeout=30)
    for _ in range(20):
        query = subprocess.run(["sc.exe", "query", "SEVPNCLIENT"],
                               capture_output=True, text=True, errors='replace', timeout=10)
        if query.returncode != 0:
            break
        time.sleep(1)

    subprocess.run(["reg.exe", "delete", CUSTOM_UNINSTALL_KEY, "/f", "/reg:64"],
                   capture_output=True, text=True, errors='replace', timeout=30)
    subprocess.run(["reg.exe", "delete", OFFICIAL_UNINSTALL_KEY, "/f", "/reg:64"],
                   capture_output=True, text=True, errors='replace', timeout=30)

    for shortcut_name in ("VPN Gate.lnk", "SoftEther VPN Client Manager.lnk"):
        shortcut = os.path.join(os.path.expanduser("~"), "Desktop", shortcut_name)
        try:
            os.remove(shortcut)
        except OSError:
            pass

    shutil.rmtree(CUSTOM_TARGET_DIR, ignore_errors=True)
    shutil.rmtree(OFFICIAL_TARGET_DIR, ignore_errors=True)


def deploy_files(installer_exe, package_dir, work_dir):
    """从官方安装器资源和 ZIP 根目录部署 VPN Gate 文件。"""
    seven_zip = find_7z()
    if not seven_zip:
        raise RuntimeError("未找到 7-Zip，无法自动部署 VPN Gate")

    extract_dir = os.path.join(work_dir, "installer_resources")
    os.makedirs(extract_dir, exist_ok=True)
    result = subprocess.run([seven_zip, "x", installer_exe, f"-o{extract_dir}", "-y", "-ba"],
                            capture_output=True, text=True, errors='replace', timeout=120)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout)[:300]
        raise RuntimeError(f"7z 提取安装器失败：{detail}")

    rsrc_dir = os.path.join(extract_dir, ".rsrc", "0", "DATAFILE")
    if not os.path.isdir(rsrc_dir):
        raise RuntimeError("安装器资源目录不存在")

    os.makedirs(OFFICIAL_TARGET_DIR, exist_ok=True)
    for src_name, dst_name in INSTALLER_FILES:
        src = os.path.join(rsrc_dir, src_name)
        dst = os.path.join(OFFICIAL_TARGET_DIR, dst_name)
        if not os.path.isfile(src):
            print(f"  警告：缺少 {src_name}，已跳过", flush=True)
            continue
        if src_name in ("RAW_HAMCORE.SE2", "INSTALL_SRC.DAT", "VPNWEB.CAB"):
            shutil.copy2(src, dst)
            size = os.path.getsize(dst)
        else:
            data = decompress_embedded_resource(src)
            with open(dst, "wb") as f:
                f.write(data)
            size = len(data)
        log(f"  {dst_name} ({size:,} bytes)")

    for name in ZIP_PLUGIN_FILES:
        src = os.path.join(package_dir, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(OFFICIAL_TARGET_DIR, name))
            log(f"  {name}")


def install_driver_signing_certificates():
    """离线导入 VPN Gate 虚拟网卡驱动需要的 Microsoft 证书。

    只导入 Neo6 虚拟网卡驱动签名链需要的两个公开 Microsoft 证书，
    不访问网络，也不关闭驱动签名校验。
    """
    cert_dir = os.path.join(tempfile.gettempdir(), "winbox_vpngate_driver_certs")
    os.makedirs(cert_dir, exist_ok=True)
    root_path = os.path.join(cert_dir, "MicrosoftRootCertificateAuthority2010.cer")
    ca_path = os.path.join(cert_dir, "MicrosoftWindowsThirdPartyComponentCA2012.cer")

    with open(root_path, "wb") as f:
        f.write(base64.b64decode(MICROSOFT_ROOT_CA_2010_B64))
    with open(ca_path, "wb") as f:
        f.write(base64.b64decode(MICROSOFT_THIRD_PARTY_COMPONENT_CA_2012_B64))

    commands = [
        ["certutil.exe", "-addstore", "-f", "root", root_path],
        ["certutil.exe", "-addstore", "-f", "ca", ca_path],
    ]
    for cmd in commands:
        result = subprocess.run(cmd, capture_output=True, text=True, errors='replace', timeout=60)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout)[:300]
            print(f"  警告：驱动签名证书导入失败：{detail}", flush=True)
            return False

    subprocess.run(["certutil.exe", "-urlcache", "*", "delete"],
                   capture_output=True, text=True, errors='replace', timeout=60)
    subprocess.run(["certutil.exe", "-setreg", r"chain\ChainCacheResyncFiletime", "@now"],
                   capture_output=True, text=True, errors='replace', timeout=60)
    return True


def register_service():
    """注册并启动 SoftEther VPN Client 服务。"""
    exe = os.path.join(OFFICIAL_TARGET_DIR, "vpnclient_x64.exe")
    result = subprocess.run([exe, "/install", "/silent"],
                            cwd=OFFICIAL_TARGET_DIR, capture_output=True, text=True, errors='replace', timeout=60)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout)[:300]
        raise RuntimeError(f"服务注册失败：{detail}")
    subprocess.run(["sc.exe", "start", "SEVPNCLIENT"],
                   capture_output=True, text=True, errors='replace', timeout=30)
    for _ in range(20):
        query = subprocess.run(["sc.exe", "query", "SEVPNCLIENT"],
                               capture_output=True, text=True, errors='replace', timeout=10)
        if "RUNNING" in query.stdout:
            return
        time.sleep(1)
    raise RuntimeError("SEVPNCLIENT 服务启动后未进入 RUNNING 状态")


def ensure_virtual_adapter():
    """创建 VPN Gate 默认使用的 VPN 虚拟网卡。"""
    vpncmd = os.path.join(OFFICIAL_TARGET_DIR, "vpncmd_x64.exe")
    last_output = ""
    for _ in range(3):
        result = subprocess.run([vpncmd, "localhost", "/CLIENT", "/CMD", "NicCreate", "VPN"],
                                capture_output=True, text=True, errors='replace', timeout=180)
        last_output = result.stdout or result.stderr
        if result.returncode == 0 and "错误代码" not in result.stdout and "Error occurred" not in result.stdout:
            break
        if "已经存在" in result.stdout or "already exists" in result.stdout.lower():
            break
        time.sleep(3)
    list_result = subprocess.run([vpncmd, "localhost", "/CLIENT", "/CMD", "NicList"],
                                 capture_output=True, text=True, errors='replace', timeout=30)
    # 不能只查 "VPN"，因为标题里也含 VPN；这里查表格项常见输出。
    if "VPN Client Adapter - VPN" in list_result.stdout or "|VPN" in list_result.stdout or "VPN|" in list_result.stdout:
        return
    detail = (last_output or list_result.stdout or list_result.stderr)[:800]
    raise RuntimeError(f"虚拟网卡创建失败：{detail}")


def create_shortcut():
    """创建 VPN Gate 桌面快捷方式。"""
    launcher = os.path.join(OFFICIAL_TARGET_DIR, "vpngate-client.exe")
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    ps_code = (
        f"$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{desktop}\\VPN Gate.lnk'); "
        f"$sc.TargetPath = '{launcher}'; "
        f"$sc.WorkingDirectory = '{OFFICIAL_TARGET_DIR}'; "
        f"$sc.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_code],
                   capture_output=True, timeout=30)


def create_uninstaller():
    """生成 WinBox 自动部署版卸载脚本，并写入控制面板卸载项。

    卸载流程：
      1. 关闭所有 VPN Gate / SoftEther 进程。
      2. 停止并删除 SEVPNCLIENT 服务。
      3. 用 vpncmd 删除所有 SoftEther 虚拟网卡。
      4. 用 pnputil 强制移除所有 VPN Client Adapter PnP 设备。
      5. 删除注册表卸装项、桌面快捷方式、安装目录。
    """
    uninstall_path = os.path.join(OFFICIAL_TARGET_DIR, "uninstall_vpngate.ps1")
    vpncmd_path = os.path.join(OFFICIAL_TARGET_DIR, "vpncmd_x64.exe")
    # PowerShell 脚本内嵌路径需用双反斜杠
    vpncmd_ps = vpncmd_path.replace("\\", "\\\\")
    target_dir_ps = OFFICIAL_TARGET_DIR.replace("\\", "\\\\")
    ps1 = f'''param([switch]$TempRun)
$ErrorActionPreference = 'SilentlyContinue'
function Test-Admin {{
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}}
if (-not $TempRun) {{
    $tempScript = Join-Path $env:TEMP 'uninstall_vpngate.ps1'
    Copy-Item -LiteralPath $PSCommandPath -Destination $tempScript -Force
    $args = @('-NoProfile','-ExecutionPolicy','Bypass','-File',$tempScript,'-TempRun')
    if (-not (Test-Admin)) {{ Start-Process -FilePath 'powershell.exe' -ArgumentList $args -Verb RunAs; exit }}
    Start-Process -FilePath 'powershell.exe' -ArgumentList $args -Wait; exit
}}
if (-not (Test-Admin)) {{
    $args = @('-NoProfile','-ExecutionPolicy','Bypass','-File',$PSCommandPath,'-TempRun')
    Start-Process -FilePath 'powershell.exe' -ArgumentList $args -Verb RunAs; exit
}}
Stop-Process -Name 'vpngate-client' -Force
Stop-Process -Name 'vpncmgr_x64' -Force
Stop-Process -Name 'vpnclient_x64' -Force
& sc.exe stop SEVPNCLIENT | Out-Null
Start-Sleep -Seconds 2
& sc.exe delete SEVPNCLIENT | Out-Null
# Delete all SoftEther virtual adapters via NicList -> NicDelete
$vpncmd = "{vpncmd_ps}"
if (Test-Path -LiteralPath $vpncmd) {{
    $nicList = & $vpncmd localhost /CLIENT /CMD NicList 2>&1
    $nicNames = @()
    $inTable = $false
    foreach ($line in $nicList) {{
        if ($line -match '^[-]+\\|[-]+') {{ $inTable = $true; continue }}
        if ($inTable -and $line -match '^\\|\\s*(\\S+)\\s*\\|') {{ $nicNames += $matches[1] }}
    }}
    foreach ($nic in $nicNames) {{
        & $vpncmd localhost /CLIENT /CMD NicDelete $nic 2>&1 | Out-Null
    }}
}}
# pnputil remove all VPN Client Adapter / Neo6 devices
$devices = & pnputil /enum-devices /class "Net" 2>&1
$instanceIds = @()
foreach ($line in $devices) {{
    if ($line -match 'Instance ID:\\s+(.*VPN.*Client.*Adapter.*)') {{ $instanceIds += $matches[1] }}
    if ($line -match 'Instance ID:\\s+(.*Neo6.*)') {{ $instanceIds += $matches[1] }}
}}
foreach ($id in $instanceIds) {{
    & pnputil /remove-device $id 2>&1 | Out-Null
}}
& reg.exe delete 'HKLM\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\VPN Gate' /f /reg:64 | Out-Null
Remove-Item -LiteralPath (Join-Path $env:USERPROFILE 'Desktop\\VPN Gate.lnk') -Force
Start-Sleep -Seconds 2
Remove-Item -LiteralPath '{target_dir_ps}' -Recurse -Force
Remove-Item -LiteralPath $PSCommandPath -Force
'''
    with open(uninstall_path, "wb") as f:
        f.write(ps1.replace("\n", "\r\n").encode("utf-8-sig"))

    size_kb = 0
    for root, dirs, files in os.walk(OFFICIAL_TARGET_DIR):
        for name in files:
            try:
                size_kb += os.path.getsize(os.path.join(root, name)) // 1024
            except OSError:
                pass
    values = [
        ("DisplayName", "REG_SZ", "VPN Gate"),
        ("DisplayVersion", "REG_SZ", "4.44.9807"),
        ("Publisher", "REG_SZ", "VPN Gate / SoftEther VPN Project"),
        ("InstallLocation", "REG_SZ", OFFICIAL_TARGET_DIR),
        ("DisplayIcon", "REG_SZ", os.path.join(OFFICIAL_TARGET_DIR, "vpngate-client.exe")),
        ("UninstallString", "REG_SZ", f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{uninstall_path}"'),
        ("QuietUninstallString", "REG_SZ", f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{uninstall_path}"'),
        ("EstimatedSize", "REG_DWORD", str(size_kb)),
        ("NoModify", "REG_DWORD", "1"),
        ("NoRepair", "REG_DWORD", "1"),
    ]
    for name, reg_type, value in values:
        subprocess.run(["reg.exe", "add", CUSTOM_UNINSTALL_KEY, "/v", name, "/t", reg_type, "/d", value, "/f", "/reg:64"],
                       capture_output=True, text=True, errors='replace', timeout=30)


def main():
    if len(sys.argv) < 2:
        print(json.dumps({"success": False, "error": "缺少下载包路径参数"}, ensure_ascii=False))
        sys.exit(1)

    download_path = sys.argv[1]
    if not os.path.isfile(download_path):
        print(json.dumps({"success": False, "error": f"下载包不存在：{download_path}"}, ensure_ascii=False))
        sys.exit(1)

    supplied_workspace = sys.argv[5] if len(sys.argv) > 5 and sys.argv[5] not in ("", ".") else ""
    owns_workspace = not supplied_workspace
    work_dir = tempfile.mkdtemp(prefix="VPNGateAuto_") if owns_workspace else os.path.join(supplied_workspace, "vpngate")
    if not owns_workspace:
        os.makedirs(work_dir, exist_ok=True)
    global LOG_PATH
    LOG_PATH = diagnostic_log_path(work_dir, "VPNGate_update.log")
    try:
        log("正在备份 VPN Gate 用户配置...")
        config_backup_dir = backup_user_configs(work_dir)

        log("正在清理旧的 VPN Gate 安装...")
        cleanup_previous_install()

        log("正在离线导入 VPN Gate 虚拟网卡驱动签名证书...")
        if install_driver_signing_certificates():
            log("VPN Gate 驱动签名证书已导入。")

        log("正在解压 VPN Gate 下载包...")
        installer = extract_zip_package(download_path, work_dir)
        if not installer:
            print(json.dumps({"success": False, "error": "ZIP 中未找到 VPN Gate 安装器 EXE"}, ensure_ascii=False))
            sys.exit(1)

        log("正在自动部署 VPN Gate 文件...")
        deploy_files(installer, work_dir, work_dir)

        log("正在还原 VPN Gate 用户配置...")
        restore_user_configs(config_backup_dir)

        log("正在注册并启动 VPN Client 服务...")
        register_service()

        log("跳过更新阶段虚拟网卡创建，交由 VPN Gate 图形界面按需创建。")

        log("正在创建快捷方式和卸载项...")
        create_shortcut()
        create_uninstaller()

    except Exception as e:
        log(f"ERROR: {e}")
        print(json.dumps({"success": False, "error": f"VPN Gate 自动部署异常：{e}"}, ensure_ascii=False))
        sys.exit(1)
    finally:
        if owns_workspace:
            shutil.rmtree(work_dir, ignore_errors=True)

    print(json.dumps({
        "success": True,
        "message": "VPN Gate 自动部署完成，已保留用户原有配置。",
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
