"""通用 Windows 补丁安装脚本。

主要作用：
  在某些系统（企业版/精简版/第三方封装）上，Windows Update 服务被禁用或
  安装策略被修改，导致直接双击 .msu 无法安装补丁。本脚本通过以下步骤
  绕过限制，帮用户把补丁装上：

  1. 停止 wuauserv 服务，解除 Windows Update 对补丁安装的拦截。
  2. 如果输入是 .msu，先用 Expand 解压为 .cab 文件。
  3. 用 DISM /online /add-package 逐个安装 .cab。
  4. 如果 DISM 直接安装失败，尝试先 Expand .cab 再逐个安装子 .cab。
  5. 恢复 wuauserv 服务原始状态。

适用范围：
  所有 .msu 和 .cab 格式的 Windows 累积更新/安全补丁，
  包括 Win10 和 Win11 各版本。不硬编码任何特定补丁信息，
  纯靠输入文件路径工作。

参数：
  sys.argv[1] = 下载包路径（.msu 或 .cab 文件）
  sys.argv[2] = 安装目录（补丁安装不需要，忽略）
   sys.argv[3] = 目标目录（忽略）
   sys.argv[4] = 软件名称（用于日志）
   sys.argv[5] = WinBox 本次更新的可写工作目录（可选）

退出码：
  0    = 成功（含需要重启的情况）
  1    = 失败

输出 JSON 字段：
  success         布尔，是否成功
  message         人类可读结果描述
  reboot_required 布尔，安装后是否需要重启
  log             日志文件路径（排查用）
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import re
from pathlib import Path
from diagnostic_paths import diagnostic_log_path

from windows_patch_diagnostics import (
    command_output_summary,
    display_exit_code,
    is_legacy_cab_msu,
    validate_external_package,
)


CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SYSTEM_ROOT = Path(os.environ.get("SystemRoot", r"C:\Windows"))
DISM_EXE = SYSTEM_ROOT / "System32" / "dism.exe"
EXPAND_EXE = SYSTEM_ROOT / "System32" / "expand.exe"
SC_EXE = SYSTEM_ROOT / "System32" / "sc.exe"
NET_EXE = SYSTEM_ROOT / "System32" / "net.exe"


LOG_PATH = diagnostic_log_path(None, "WinBox_WindowsPatch.log")
CANCEL_PATH = Path(tempfile.gettempdir()) / "WinBox_WindowsPatch.cancel"
# 大型 MSU/CAB 在老电脑、机械硬盘或低速系统上可能需要很长时间。
# 这里限制的是单次 DISM 命令，不是整个更新流程；超过 2 小时仍未退出才认为卡死。
DISM_TIMEOUT = 2 * 60 * 60
HEARTBEAT_INTERVAL = 10

# 与下载Windows更新.py 保持一致。安装前将软件项、Catalog 清单和当前系统三者
# 交叉比对；Catalog 已确认的 24H2/25H2 共用包不依赖包内基础 Build 推断。
WINDOWS_RELEASE_TARGETS = {
    "Win10 1607": {"product": "Windows 10", "release": "1607", "build": "14393"},
    "Win10 1809": {"product": "Windows 10", "release": "1809", "build": "17763"},
    "Win10 21H2": {"product": "Windows 10", "release": "21H2", "build": "19044"},
    "Win11 22H2": {"product": "Windows 11", "release": "22H2", "build": "22621"},
    "Win11 23H2": {"product": "Windows 11", "release": "23H2", "build": "22631"},
    "Win11 24H2": {"product": "Windows 11", "release": "24H2", "build": "26100"},
    "Win11 25H2": {"product": "Windows 11", "release": "25H2", "build": "26200"},
}


class UpdateCancelled(Exception):
    """用户请求停止补丁安装时使用的内部异常。"""


# ======================================================================
# 输出和日志
# ======================================================================

def output_json(payload: dict, exit_code: int = 0) -> None:
    """输出 WinBox 可解析的 JSON，并用指定退出码结束脚本。"""
    print(json.dumps(payload, ensure_ascii=False), flush=True)
    sys.exit(exit_code)


def log(message: str) -> None:
    """同时输出到控制台和临时日志，便于 WinBox 只显示退出码时继续排查。"""
    print(message, flush=True)
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(message + "\n")
    except OSError:
        pass


def configure_runtime_paths(workspace_dir: Path | None) -> None:
    """诊断日志放 TEMP，取消标记保持在 WinBox 提供的工作目录。

    参数：workspace_dir 是命令行第五个参数解析出的可写目录；为空时才回退系统临时目录。
    返回值：无。
    副作用：修改本模块的 LOG_PATH 和 CANCEL_PATH；目录不存在时会创建它。
    调用限制：必须在首次写日志、删除旧取消标记之前调用，避免多个补丁任务覆盖同一日志。
    """
    global LOG_PATH, CANCEL_PATH
    if workspace_dir is not None:
        workspace_dir.mkdir(parents=True, exist_ok=True)
        LOG_PATH = diagnostic_log_path(workspace_dir, "WinBox_WindowsPatch.log")
        CANCEL_PATH = workspace_dir / "WinBox_WindowsPatch.cancel"
        return
    LOG_PATH = diagnostic_log_path(None, "WinBox_WindowsPatch.log")
    CANCEL_PATH = Path(tempfile.gettempdir()) / "WinBox_WindowsPatch.cancel"


def run_command(command: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    """运行外部命令并记录输出。

    参数：
        command: 完整命令参数列表，不经过 shell，避免路径空格被误拆。
        timeout: 超时秒数，DISM 安装大补丁可能较慢，默认 5 分钟。
    返回：
        subprocess.CompletedProcess，调用方根据 returncode 判断成功失败。
    副作用：
        将命令和输出写入日志文件。
    """
    log("运行命令：" + " ".join(f'"{c}"' if " " in c else c for c in command))
    started_at = time.monotonic()
    last_heartbeat = started_at
    process = None
    combined_output = ""
    try:
        # DISM 会持续输出进度信息。直接 capture_output 可能把管道写满，
        # 造成 DISM 等待读取而表现为“空白窗口卡死”；改用临时文件重定向，
        # 同时轮询取消标记和超时，确保进程不会无限等待。
        with tempfile.TemporaryFile(mode="w+b") as output_file:
            process = subprocess.Popen(
                command,
                stdout=output_file,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
            while process.poll() is None:
                elapsed = time.monotonic() - started_at
                if CANCEL_PATH.exists():
                    log("收到停止更新请求，正在终止当前命令...")
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                    raise UpdateCancelled()
                if elapsed >= timeout:
                    log(f"命令超时（{timeout} 秒），正在终止当前命令...")
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                    raise subprocess.TimeoutExpired(command, timeout)
                if time.monotonic() - last_heartbeat >= HEARTBEAT_INTERVAL:
                    log(f"命令仍在运行，已耗时 {int(elapsed)} 秒...")
                    last_heartbeat = time.monotonic()
                time.sleep(1)
            return_code = process.returncode
            output_file.seek(0)
            combined_output = output_file.read().decode("mbcs", errors="replace")
            # 将输出附在结果上，后续失败消息可提取关键行，而不仅仅显示退出码。
            result = subprocess.CompletedProcess(command, return_code, stdout=combined_output)
    except (UpdateCancelled, subprocess.TimeoutExpired):
        raise
    except OSError as exc:
        message = f"无法启动命令 {command[0] if command else '未知程序'}：{exc}"
        log(message)
        return subprocess.CompletedProcess(command, -1, stdout=message)
    if combined_output:
        # DISM 输出可能很长，只记录关键行
        for line in combined_output.strip().splitlines():
            stripped = line.strip()
            if stripped:
                log("  " + stripped)
    log(f"退出码：{result.returncode}")
    return result


# ======================================================================
# wuauserv 服务状态管理
# ======================================================================

def save_wuauserv_state() -> str:
    """读取 wuauserv 服务当前的启动类型，返回原始值。

    返回值格式与 sc.exe 输出一致，例如 "2" (AUTO_START)、
    "3" (DEMAND_START)、"4" (DISABLED) 等。
    如果读取失败，返回 "2"（AUTO_START）作为安全默认值，
    避免恢复时把服务设成错误状态。
    """
    result = subprocess.run(
        [str(SC_EXE), "qc", "wuauserv"],
        capture_output=True,
        text=True,
        encoding="mbcs",
        errors="replace",
        timeout=15,
    )
    # sc qc 输出格式：
    # START_TYPE : 2 AUTO_START
    for line in result.stdout.splitlines():
        if "START_TYPE" in line.upper():
            parts = line.split()
            for part in parts:
                if part.isdigit():
                    log(f"wuauserv 原始启动类型：{part}")
                    return part
    log("警告：无法读取 wuauserv 启动类型，默认使用 2 (AUTO_START)")
    return "2"


def stop_wuauserv() -> None:
    """停止 wuauserv 服务并设为手动启动，解除补丁安装拦截。

    某些系统上 wuauserv 正在运行时会锁定补丁文件，或阻止 DISM
    注册新补丁。必须先停止服务才能安装。
    """
    log("正在停止 wuauserv 服务...")
    subprocess.run(
        [str(SC_EXE), "config", "wuauserv", "start=", "demand"],
        capture_output=True, timeout=15,
    )
    result = subprocess.run(
        [str(NET_EXE), "stop", "wuauserv"],
        capture_output=True,
        text=True,
        encoding="mbcs",
        errors="replace",
        timeout=60,
    )
    if result.returncode == 0:
        log("wuauserv 已停止")
    else:
        # 服务可能本来就没在运行，不算错误
        log(f"wuauserv 停止结果：退出码 {result.returncode}（可能本来就没运行）")


def restore_wuauserv_state(original_start_type: str) -> None:
    """将 wuauserv 服务恢复到安装前的启动类型。

    参数：
        original_start_type: save_wuauserv_state 返回的原始值。
    副作用：
        修改 wuauserv 服务的启动类型配置。
    """
    log(f"正在恢复 wuauserv 启动类型为 {original_start_type}...")
    subprocess.run(
        [str(SC_EXE), "config", "wuauserv", "start=", original_start_type],
        capture_output=True, timeout=15,
    )
    log("wuauserv 服务状态已恢复")


def package_kb_number(download_path: Path) -> str:
    """从下载包文件名提取 KB 编号，供安装后核验使用。"""
    match = re.search(r"KB\d{6,8}", download_path.name, re.IGNORECASE)
    return match.group(0).upper() if match else ""


def verify_kb_installed(kb_number: str) -> tuple[bool, str]:
    """通过 Win32 热修复记录和 DISM 包列表确认 KB 是否已安装。

    返回值：(是否找到，核验说明)。某些累计更新重启前只会显示为
    Pending，因此调用方对 DISM 返回 3010 时仍保留“需要重启”的成功结果。
    """
    if not kb_number:
        return True, "文件名没有 KB 编号，跳过 KB 核验"

    powershell = SYSTEM_ROOT / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    hotfix_command = (
        "$ErrorActionPreference='SilentlyContinue'; "
        f"if (Get-HotFix -Id '{kb_number}' -ErrorAction SilentlyContinue) "
        "{ exit 0 }; exit 1"
    )
    try:
        hotfix = subprocess.run(
            [str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", hotfix_command],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="replace",
            timeout=60,
            creationflags=CREATE_NO_WINDOW,
        )
        if hotfix.returncode == 0:
            return True, f"Get-HotFix 已找到 {kb_number}"
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"Get-HotFix 核验异常：{exc}")

    try:
        packages = subprocess.run(
            [str(DISM_EXE), "/Online", "/Get-Packages", "/Format:Table"],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="replace",
            timeout=120,
            creationflags=CREATE_NO_WINDOW,
        )
        if kb_number.casefold() in packages.stdout.casefold():
            return True, f"DISM 包列表已找到 {kb_number}"
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"DISM 包列表核验异常：{exc}")

    return False, f"Get-HotFix 和 DISM 包列表都未找到 {kb_number}"


# ======================================================================
# 补丁安装核心逻辑
# ======================================================================

def detect_architecture() -> str:
    """检测当前系统架构，返回 'x64' 或 'x86'。"""
    if os.path.exists(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "SysWOW64")):
        if os.environ.get("PROCESSOR_ARCHITEW6432") == "AMD64":
            return "x64"
        proc = os.environ.get("PROCESSOR_ARCHITECTURE", "")
        if proc != "x86":
            return "x64"
    return "x86"


def validate_package_release(download_path: Path, software_name: str) -> tuple[bool, str]:
    """\u5b89\u88c5\u524d\u6821\u9a8c\u8865\u4e01\u76ee\u6807\u3001\u5f53\u524d\u7cfb\u7edf\u7248\u672c\u548c\u67b6\u6784\u3002

    \u6709 Catalog \u786e\u8ba4\u5355\u65f6\u4e25\u683c\u4ea4\u53c9\u6838\u5bf9\uff1b\u5916\u90e8\u4e0b\u8f7d\u7684 MSU \u6ca1\u6709\u786e\u8ba4\u5355\u65f6\uff0c
    \u6838\u5bf9\u539f\u59cb\u547d\u540d\u3001\u5bb9\u5668\u548c\u6587\u4ef6\u540d\u6307\u7eb9\uff0c\u6700\u7ec8\u4ea4\u7ed9 Windows \u6821\u9a8c\u9002\u7528\u6027\u3002
    \u6b64\u51fd\u6570\u53ea\u8bfb\u6587\u4ef6\u548c\u7cfb\u7edf\u7248\u672c\uff0c\u4e0d\u64cd\u4f5c\u670d\u52a1\u6216\u6267\u884c\u5b89\u88c5\u3002"""
    normalized_name = re.sub(r"\s+", "", software_name or "")
    expected = next(
        (
            target for key, target in WINDOWS_RELEASE_TARGETS.items()
            if re.sub(r"\s+", "", key).casefold() in normalized_name.casefold()
        ),
        None,
    )
    if not expected:
        return False, f"无法识别更新项目标版本：{software_name}"

    metadata_path = download_path.with_name(download_path.name + ".winbox-update.json")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        try:
            current_build = str(sys.getwindowsversion().build)
        except AttributeError:
            return False, "Unable to read Windows build"
        return validate_external_package(download_path, expected, current_build, detect_architecture(),
                                         cancelled=lambda: CANCEL_PATH.exists())
    except (OSError, json.JSONDecodeError) as exc:
        return False, (
            f"缺少或损坏 Catalog 包校验清单：{metadata_path.name}（{exc}）。"
            "请在下载页重新检测并下载该月度更新。"
        )

    if not isinstance(metadata, dict) or metadata.get("schema") != 1:
        return False, "Catalog 包校验清单格式无效，请重新检测并下载该月度更新。"
    if str(metadata.get("filename", "")) != download_path.name:
        return False, "Catalog 清单记录的文件名与当前安装包不一致，已拒绝安装。"

    kb_number = str(metadata.get("kb", "") or "").upper()
    target = metadata.get("target")
    title = str(metadata.get("catalog_title", "") or "")
    if not isinstance(target, dict) or not re.fullmatch(r"KB\d{6,8}", kb_number):
        return False, "Catalog 清单缺少有效 KB 或目标版本信息，已拒绝安装。"
    if kb_number.casefold() not in download_path.name.casefold():
        return False, f"安装包文件名不包含清单记录的 {kb_number}，已拒绝安装。"
    if any(str(target.get(key, "")) != expected[key] for key in ("product", "release", "build")):
        return False, "Catalog 清单目标版本与当前更新项不一致，已拒绝安装。"

    expected_arch = detect_architecture()
    metadata_arch = str(target.get("architecture", "") or "").lower()
    if metadata_arch != expected_arch or metadata_arch not in download_path.name.casefold():
        return False, "Catalog 清单、安装包文件名或当前系统的架构不一致，已拒绝安装。"

    try:
        current_build = str(sys.getwindowsversion().build)
    except AttributeError:
        return False, "无法读取当前 Windows Build，已拒绝安装月度更新。"
    if current_build != expected["build"]:
        return False, (
            f"当前系统 Build 为 {current_build}，但 {software_name} 仅适用于 "
            f"Build {expected['build']}。请在对应 Windows 发布版本中执行更新。"
        )

    title_lower = title.casefold()
    required_title = f"cumulative update for {expected['product']}".casefold()
    if (
        required_title not in title_lower
        or expected["release"].casefold() not in title_lower
        or metadata_arch not in title_lower
        or "preview" in title_lower
        or "dynamic cumulative update" in title_lower
        or ".net" in title_lower
    ):
        return False, "Catalog 清单标题不是可确认的目标 Windows 月度累计更新，已拒绝安装。"
    return True, f"Catalog 清单已确认 {expected['product']} {expected['release']} {metadata_arch} {kb_number}"


def expand_msu(msu_path: Path, work_dir: Path) -> list[Path]:
    """将 .msu 文件解压为 .cab 文件列表。

    .msu 本质是 CAB 压缩包的容器，内部包含一个或多个 .cab 文件
    以及 WSUSSCAN.cab、*.xml、*.txt 等元数据文件。
    本函数用 Windows 内置 Expand 命令解压，然后过滤掉非补丁文件。

    参数：
        msu_path: .msu 文件完整路径。
        work_dir: 临时工作目录，解压到此目录下的 cab 子目录。
    返回：
        解压出的 .cab 补丁文件路径列表（已排除 WSUSSCAN.cab 等元数据）。
    异常：
        如果 Expand 命令失败或未找到任何 .cab 文件，抛出 RuntimeError。
    """
    cab_dir = work_dir / "cab"
    cab_dir.mkdir(exist_ok=True)

    log(f"正在解压 {msu_path.name}...")
    result = run_command(
        [str(EXPAND_EXE), "-F:*", str(msu_path), str(cab_dir)],
        timeout=120,
    )
    if result.returncode != 0:
        output = command_output_summary(result)
        message = f"Expand 解压 .msu 失败，退出码 {display_exit_code(result.returncode)}"
        if output:
            message += f"；Expand 输出：{output}"
        else:
            message += "；Expand 未输出具体原因，请检查下载包是否完整。"
        raise RuntimeError(message)

    # 删除不需要的元数据文件
    for pattern in ("WSUSSCAN.cab", "*.xml", "*.txt"):
        for f in cab_dir.glob(pattern):
            try:
                f.unlink()
            except OSError:
                pass

    # 收集 .cab 补丁文件
    cab_files = sorted(cab_dir.glob("*.cab"))
    if not cab_files:
        raise RuntimeError(f"Expand 解压后未找到 .cab 文件，目录：{cab_dir}")

    log(f"解压完成，共 {len(cab_files)} 个 .cab 文件")
    for cab in cab_files:
        log(f"  {cab.name} ({cab.stat().st_size:,} bytes)")

    return cab_files


def install_cab_direct(cab_path: Path) -> int:
    """用 DISM 直接安装单个 .cab 补丁文件。

    这是正常的安装路径。DISM 会检查补丁是否适用于当前系统，
    如果已安装则返回特定退出码。

    返回值：
        0    = 安装成功
        3010 = 安装成功，但需要重启才能生效
        其他 = 安装失败
    """
    log(f"正在安装 {cab_path.name}（DISM 直接模式）...")
    result = run_command(
        [str(DISM_EXE), "/Online", "/Add-Package",
         f"/PackagePath:{cab_path}", "/NoRestart"],
        timeout=DISM_TIMEOUT,
    )
    return result.returncode


def install_msu_direct(msu_path: Path) -> subprocess.CompletedProcess:
    """让 DISM 直接安装新版或传统 MSU 补丁。

    参数：msu_path 是已下载的 .msu 文件。
    返回值：DISM 命令结果，调用方可同时读取退出码和关键输出。
    副作用：会通过 DISM 修改当前 Windows 系统，调用前必须已完成管理员提权。

    Windows 11 新版月度补丁可能使用 MSWIM 容器，不再是 Expand 能解开的
    传统 CAB 容器。DISM 可以直接识别这类 MSU，因此必须先尝试直接安装；
    只有直接安装失败时，才回退到旧版 MSU 的 Expand + CAB 流程。
    """

    log(f"正在安装 {msu_path.name}（DISM MSU 直接模式）...")
    result = run_command(
        [str(DISM_EXE), "/Online", "/Add-Package",
         f"/PackagePath:{msu_path}", "/NoRestart"],
        timeout=DISM_TIMEOUT,
    )
    return result


def install_cab_via_expand(cab_path: Path, work_dir: Path) -> int:
    """当 DISM 直接安装 .cab 失败时，先 Expand 再逐个安装子 .cab。

    某些补丁的 .cab 包装格式不被 DISM 直接识别，需要先用 Expand
    解压出内部的子 .cab 文件，再逐个安装。

    返回值：
        0    = 至少一个子补丁安装成功
        3010 = 安装成功但需要重启
        其他 = 全部失败
    """
    sub_dir = work_dir / "sub_cab"
    sub_dir.mkdir(exist_ok=True)

    log(f"DISM 直接安装失败，尝试 Expand 后逐个安装：{cab_path.name}")
    result = run_command(
        [str(EXPAND_EXE), "-F:*", str(cab_path), str(sub_dir)],
        timeout=120,
    )
    if result.returncode != 0:
        output = command_output_summary(result)
        message = f"Expand 子 .cab 失败，退出码 {display_exit_code(result.returncode)}"
        if output:
            message += f"；Expand 输出：{output}"
        else:
            message += "；Expand 未输出具体原因。"
        log(message)
        return result.returncode

    sub_cabs = sorted(sub_dir.glob("*.cab"))
    if not sub_cabs:
        log("Expand 后未找到子 .cab 文件")
        return 1

    log(f"Expand 完成，共 {len(sub_cabs)} 个子 .cab 文件")
    worst_exit = 0
    for sub in sub_cabs:
        log(f"  安装子补丁：{sub.name}")
        sub_result = run_command(
            [str(DISM_EXE), "/Online", "/Add-Package",
             f"/PackagePath:{sub}", "/NoRestart"],
             timeout=DISM_TIMEOUT,
        )
        rc = sub_result.returncode
        # 0 和 3010 都算成功，但3010 表示需要重启
        if rc not in (0, 3010):
            log(f"  子补丁 {sub.name} 安装失败，退出码 {rc}")
            worst_exit = rc
        elif rc == 3010:
            worst_exit = 3010

    # 清理子解压目录
    try:
        import shutil
        shutil.rmtree(sub_dir, ignore_errors=True)
    except OSError:
        pass

    return worst_exit


def install_patch(download_path: Path, workspace_dir: Path | None = None) -> tuple[bool, bool, str]:
    """安装 Windows 补丁的主流程。

    参数：
        download_path: 下载好的 .msu 或 .cab 文件路径。
    返回：
        (success, reboot_required, message) 三元组。
    """
    suffix = download_path.suffix.lower()
    arch = detect_architecture()
    kb_number = package_kb_number(download_path)
    log(f"系统架构：{arch}")
    log(f"补丁文件：{download_path.name} ({download_path.stat().st_size:,} bytes)")
    log(f"目标 KB：{kb_number or '未从文件名识别'}")

    owns_workspace = workspace_dir is None
    work_dir = Path(tempfile.mkdtemp(prefix="WinBoxPatch_")) if owns_workspace else workspace_dir / "windows-patch"
    work_dir.mkdir(parents=True, exist_ok=True)
    log(f"临时工作目录：{work_dir}")

    try:
        # 新版 Windows 11 月度补丁可能是 MSWIM 容器，Expand 只会原样复制文件。
        # 先交给 DISM 直接安装；只有传统 CAB 容器型 MSU 才能回退到 Expand。
        if suffix == ".msu":
            direct_result = install_msu_direct(download_path)
            direct_rc = direct_result.returncode
            if direct_rc in (0, 3010):
                verified, verify_message = verify_kb_installed(kb_number)
                log(f"安装后核验：{verify_message}")
                if direct_rc == 0 and not verified:
                    return False, False, f"DISM 返回成功，但未确认 {kb_number or '该补丁'} 已安装"
                message = "补丁安装完成"
                if direct_rc == 3010:
                    message += "，系统需要重启才能生效"
                return True, direct_rc == 3010, message
            direct_output = command_output_summary(direct_result)
            direct_message = f"DISM 直接安装 MSU 失败，退出码 {display_exit_code(direct_rc)}"
            if direct_output:
                direct_message += f"；DISM 输出：{direct_output}"
            if not is_legacy_cab_msu(download_path):
                return (
                    False,
                    False,
                    direct_message
                    + "；该 MSU 不是 Expand 可处理的传统 CAB 容器，未继续解压。"
                    "请确认补丁适用于当前 Windows 版本、架构和服务堆栈，并完成所有挂起重启后重试。",
                )
            log(direct_message + "；确认是传统 CAB 容器，尝试 Expand 流程")
            try:
                cab_files = expand_msu(download_path, work_dir)
            except RuntimeError as exc:
                raise RuntimeError(f"{direct_message}；{exc}") from exc
            source_type = "msu"
        elif suffix == ".cab":
            cab_files = [download_path]
            source_type = "cab"
        else:
            return False, False, f"不支持的文件格式：{suffix}"

        # 第二步：逐个安装 .cab
        reboot_required = False
        installed_count = 0
        failed_count = 0

        for cab in cab_files:
            # 先尝试 DISM 直接安装
            rc = install_cab_direct(cab)

            if rc in (0, 3010):
                installed_count += 1
                if rc == 3010:
                    reboot_required = True
                log(f"  {cab.name} 安装成功" + ("（需要重启）" if rc == 3010 else ""))
                continue

            # 直接安装失败，如果是 .msu 来源，尝试 expand 后安装
            if source_type == "msu":
                rc = install_cab_via_expand(cab, work_dir)
                if rc in (0, 3010):
                    installed_count += 1
                    if rc == 3010:
                        reboot_required = True
                    log(f"  {cab.name} 通过 Expand 安装成功"
                        + ("（需要重启）" if rc == 3010 else ""))
                    continue

            failed_count += 1
            log(f"  {cab.name} 安装失败，退出码 {rc}")

        # 汇总结果
        total = len(cab_files)
        if failed_count == 0:
            verified, verify_message = verify_kb_installed(kb_number)
            log(f"安装后核验：{verify_message}")
            if not verified and not reboot_required:
                return False, False, f"安装流程结束，但未确认 {kb_number or '该补丁'} 已安装"
            msg = f"补丁安装完成，共 {installed_count} 个补丁"
            if reboot_required:
                msg += "，系统需要重启才能生效"
            return True, reboot_required, msg
        elif installed_count > 0:
            msg = (f"部分补丁安装成功（{installed_count}/{total}），"
                   f"{failed_count} 个失败")
            return True, reboot_required, msg
        else:
            return False, False, f"所有 {total} 个补丁安装失败"

    finally:
        # WinBox 提供的工作目录失败时需要保留现场，只有自建临时目录才立即删除。
        if owns_workspace:
            try:
                import shutil
                shutil.rmtree(work_dir, ignore_errors=True)
                log("临时目录已清理")
            except OSError:
                log("警告：临时目录清理失败")


# ======================================================================
# 脚本入口
# ======================================================================

def main() -> None:
    """脚本入口：校验输入、管理服务状态、调用安装流程。"""
    workspace_text = sys.argv[5] if len(sys.argv) > 5 and sys.argv[5] not in ("", ".") else ""
    workspace_dir = Path(workspace_text) if workspace_text else None
    configure_runtime_paths(workspace_dir)

    try:
        CANCEL_PATH.unlink(missing_ok=True)
    except OSError:
        pass

    log("=" * 50)
    log("Windows 补丁安装脚本（WinBox 通用版）")
    log("=" * 50)

    # 构建脚本使用此参数验证打包宿主中的依赖和入口，不执行服务、DISM 或文件修改。
    if "--winbox-self-test" in sys.argv:
        output_json({
            "success": True,
            "name": "Windows 补丁安装脚本",
            "self_test": True,
        })

    # 校验参数
    if len(sys.argv) < 2:
        output_json({"success": False, "error": "缺少下载包路径参数"}, 1)

    download_path = Path(sys.argv[1])
    if not download_path.is_file():
        output_json({"success": False, "error": f"下载包不存在：{download_path}"}, 1)

    suffix = download_path.suffix.lower()
    if suffix not in (".msu", ".cab"):
        output_json(
            {"success": False, "error": f"不支持的文件格式：{suffix}（仅支持 .msu 和 .cab）"},
            1,
        )

    software_name = sys.argv[4] if len(sys.argv) > 4 else ""
    package_valid, package_message = validate_package_release(download_path, software_name)
    log(f"补丁版本预检：{package_message}")
    if not package_valid:
        output_json({"success": False, "error": package_message, "log": str(LOG_PATH)}, 1)

    # 保存并停止 wuauserv 服务
    original_state = save_wuauserv_state()
    stop_wuauserv()

    try:
        success, reboot_required, message = install_patch(download_path, workspace_dir)
    except UpdateCancelled:
        success = False
        reboot_required = False
        message = "用户已停止补丁安装"
    except subprocess.TimeoutExpired:
        success = False
        reboot_required = False
        message = f"补丁安装超时（{DISM_TIMEOUT // 60} 分钟），已终止 DISM"
    except Exception as exc:
        log(f"ERROR: {exc}")
        success = False
        reboot_required = False
        message = f"补丁安装异常：{exc}"
    finally:
        # 无论成功失败，都恢复 wuauserv 服务状态
        restore_wuauserv_state(original_state)

    log("")
    log("=" * 50)
    log(f"结果：{message}")
    log("=" * 50)

    try:
        CANCEL_PATH.unlink(missing_ok=True)
    except OSError:
        pass

    output_json({
        "success": success,
        "message": message,
        "reboot_required": reboot_required,
        "log": str(LOG_PATH),
    }, 0 if success else 1)


if __name__ == "__main__":
    main()
