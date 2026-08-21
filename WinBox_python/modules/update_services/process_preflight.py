"""更新前进程关闭预检服务。

主要作用：收集实际运行的配置进程与更新文件占用者，并在用户确认后关闭、提权
重试和重检。这里不创建 Qt 控件，允许专用 QThread 调用；弹窗文案和用户确认
由 main_pages.update_confirmations 在主线程完成。
"""

import os
import time
from pathlib import Path

from modules.config_manager import resolve_portable_path
from modules.platform_services.process_service import (
    close_processes_by_pids,
    find_processes_holding_file,
    get_process_executable_path,
)
from modules.update_services.process_actions import (
    configured_running_processes,
    kill_processes_by_pids_elevated,
)


# 可以自动关闭的系统组件：关闭后 Windows 会自动重启，不会丢失数据。
_RESTARTABLE_SYSTEM_PROCS = {
    "sihost.exe",
    "taskhostw.exe",
    "taskhostex.exe",
    "dllhost.exe",
    "runtimebroker.exe",
}
_WINDOWS_ROOT = "c:\\windows"


def build_process_close_plan(config):
    """收集本次更新需要处理的实际进程和文件占用状态。

    参数：config 是标准化更新配置。返回值是包含 running_configured、locked_files、
    all_pids、system_names 的字典。副作用：只读文件写入状态和系统进程信息。

    配置进程和文件持有者会按 PID 合并，因此同一个软件自身既运行又锁住 exe 时
    只会关闭一次。调用方可用返回结果构造一次确认框。
    """

    running_configured = configured_running_processes(config)
    locked_files = collect_locked_target_files(config)
    locked_pids, system_names = categorize_holders(locked_files)
    configured_pids = process_pids(running_configured)
    return {
        "running_configured": running_configured,
        "locked_files": locked_files,
        "all_pids": merge_pids(configured_pids, locked_pids),
        "system_names": system_names,
    }


def close_confirmed_processes(config, pids):
    """关闭已获用户确认的进程，并在必要时提权重试一次。

    参数：config 是本次运行配置；pids 是确认框中已展示并确认的 PID 列表。
    返回值：(success, plan)，plan 是最终重检到的进程占用计划。
    副作用：会发送 WM_CLOSE、强制结束进程，必要时弹一次 Windows UAC。

    此函数会等待进程退出，必须只在 worker 线程中调用。无论 taskkill 或 UAC
    返回什么，都以最后一次实际进程/文件重检作为成功依据。
    """

    close_processes_by_pids(pids, graceful_wait=5)
    time.sleep(1)
    remaining = build_process_close_plan(config)
    if remaining["all_pids"]:
        # 所有 PID 都来自已确认的配置进程或文件持有者；一次 UAC 批量处理，
        # 不会按每个进程重复弹系统权限窗口。
        kill_processes_by_pids_elevated(remaining["all_pids"])
        time.sleep(1)
        remaining = build_process_close_plan(config)

    return not remaining["all_pids"] and not remaining["system_names"], remaining


def process_pids(processes):
    """从进程字典列表提取有效 PID 并去重。

    参数：processes 是包含 pid 的字典列表。返回值：整数 PID 列表。副作用：无。
    """

    pids = []
    for process in processes:
        try:
            pid = int(process.get("pid"))
        except (AttributeError, TypeError, ValueError):
            continue
        if pid > 0 and pid not in pids and pid != os.getpid():
            pids.append(pid)
    return pids


def merge_pids(*pid_groups):
    """合并多组 PID，保留首次出现顺序。"""

    merged = []
    for group in pid_groups:
        for pid in group:
            if pid not in merged:
                merged.append(pid)
    return merged


def holder_is_system(holder):
    """判断文件持有进程是否属于不应自动关闭的 Windows 系统进程。

    参数：holder 是包含 name/pid 的字典，可能带 own_image 标记。返回值：布尔值。
    副作用：读取一次可执行文件路径。路径未知时保守视为系统进程，避免误关；
    目标软件自身映像带 own_image 标记时例外，允许按用户确认关闭。
    """

    if holder.get("own_image"):
        return False
    exe_path = str(get_process_executable_path(holder.get("pid")) or "").lower()
    if not exe_path:
        return True
    if not exe_path.startswith(_WINDOWS_ROOT):
        return False
    return os.path.basename(exe_path).lower() not in _RESTARTABLE_SYSTEM_PROCS


def categorize_holders(locked_files):
    """把文件持有者分成可关闭 PID 和不可自动关闭的系统进程名。

    参数：locked_files 是 [(文件路径, 持有者列表)]。返回值：(pids, system_names)。
    副作用：只查询进程路径，不关闭进程。
    """

    closable_pids = []
    system_names = set()
    seen = set()
    for _, holders in locked_files:
        for holder in holders:
            try:
                pid = int(holder.get("pid"))
            except (TypeError, ValueError):
                continue
            if pid in seen:
                continue
            seen.add(pid)
            if pid == os.getpid():
                continue
            if holder_is_system(holder):
                system_names.add(str(holder.get("name", "")))
            else:
                closable_pids.append(pid)
    return closable_pids, system_names


def collect_locked_target_files(config):
    """收集更新目标目录中当前无法写入的文件及其持有进程。

    参数：config 读取 target_dirs、install_dir、target_dir。返回值：占用文件列表。
    副作用：用只读方式探测写入权限和 tasklist 持有者信息，不修改目标文件。
    """

    raw_dirs = list(config.get("target_dirs", []) or [])
    if config.get("install_dir"):
        raw_dirs.append(config["install_dir"])
    if config.get("target_dir"):
        raw_dirs.append(config["target_dir"])

    locked = []
    for raw in raw_dirs:
        text = str(raw or "").strip()
        if not text:
            continue
        try:
            directory = resolve_portable_path(text)
        except Exception:
            continue
        locked.extend(find_locked_files(directory))
    return locked


def find_locked_files(directory):
    """扫描一个目录内无法以读写模式打开的文件。

    参数：directory 是目录路径。返回值：占用文件列表。副作用：只尝试打开文件，
    不写入内容；读取失败时查询潜在持有进程。
    """

    directory = Path(directory)
    if not directory.is_dir():
        return []

    locked = []
    for item in directory.rglob("*"):
        if not item.is_file():
            continue
        try:
            with open(item, "r+b"):
                pass
        except OSError:
            holders = find_processes_holding_file(str(item))
            locked.append((str(item), holders))
    return locked
