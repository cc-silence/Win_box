"""hashcat 本体探测：版本与所选后端的 GPU 设备列表，只读不跑包。"""

import re
import subprocess
import time
from pathlib import Path

from modules.platform_services.runtime import is_windows, subprocess_creationflags
from modules.platform_services.windows_compute_host import WindowsComputeHost, probe_windows_compute_host

from .models import CrackDevice
from .cpu_runtime_guidance import host_detection_notes


_PROBE_TIMEOUT = 60


def runtime_error_hint(text, cpu_only=False):
    """按明确的后端缺失签名返回中文说明；未知错误不推断驱动故障。"""

    if cpu_only and re.search(r"no devices (?:found|left)|no .*cpu.*device", str(text or ""), re.IGNORECASE):
        return "Hashcat 未找到通过筛选的 CPU OpenCL 设备；WinBox 的 CPU 字典模式使用内置后端，无需 Hashcat 或 OpenCL。"
    if not re.search(r"no\s+(?:opencl,?\s*(?:hip\s+or\s+)?cuda|opencl|cuda|hip)\s+compatible\s+platform", str(text or ""), re.IGNORECASE):
        return ""
    return (
        "hashcat 未发现任何可用的 OpenCL/HIP/CUDA 计算平台，无法开始计算；此报错不是握手包或字典错误。"
        "WinBox 的 CPU 字典模式使用内置后端，无需 Hashcat 或 OpenCL；可切换 CPU 后使用支持的字典任务。"
        "GPU 模式需要受支持的显卡及对应计算运行时。"
        "如果在 VMware 虚拟机中运行，VMware SVGA 3D 等虚拟显示适配器通常不提供 CUDA/HIP 计算能力，"
        "宿主机有显卡不等于虚拟机内可用；使用 GPU 需真正受支持的显卡透传及虚拟机内对应运行时，或改在宿主机运行。"
        "虚拟机可使用内置 CPU 字典后端；GPU 仍需确认本机或虚拟机可用的硬件与运行时，再点“检测设备”。"
    )


def _run_capture(exe, args, cancel_event=None, timeout=None):
    """隐藏控制台运行 hashcat 短命令，支持取消与超时。"""

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("设备操作已取消。")
    process = subprocess.Popen(
        [str(exe), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=subprocess_creationflags(),
        # hashcat 用相对路径找 OpenCL/ 与 modules/，必须以其所在目录为工作目录。
        cwd=str(Path(str(exe)).parent),
    )
    deadline = time.monotonic() + (timeout if timeout is not None else _PROBE_TIMEOUT)
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("设备操作已取消。")
            if time.monotonic() >= deadline:
                raise TimeoutError("hashcat 设备操作超时。")
            try:
                output, _ = process.communicate(timeout=0.2)
                return process.returncode, output.decode("utf-8", errors="replace")
            except subprocess.TimeoutExpired:
                continue
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()


def probe_hashcat(exe, cancel_event=None, *, settings=None):
    """探测 hashcat 版本与可用设备。

    参数 exe 是 hashcat 可执行文件，settings 提供显式后端偏好。返回值 (version, devices, warnings)：
    version 为空表示不可用；devices 是 CrackDevice 元组，device_id 取 hashcat
    的 -d 编号（输出编号已经是从 1 开始，不再减一）；warnings 是直白提示，
    如缺 GPU 运行时。副作用仅启动短进程，不跑包、不写文件。
    """

    try:
        host = probe_windows_compute_host(cancel_event)
    except (OSError, TimeoutError) as exc:
        host = WindowsComputeHost(errors=(f"本机 CPU/Windows 信息读取失败：{exc}；请重新检测设备。",))
    host_notes = host_detection_notes(host)
    exe = str(exe or "").strip()
    if not exe or not Path(exe).is_file():
        return "", (), (*host_notes, "未找到 hashcat，请在跑包设置中选择 hashcat.exe。")
    try:
        code, output = _run_capture(exe, ["--version"], cancel_event)
    except (OSError, RuntimeError, TimeoutError) as exc:
        return "", (), (*host_notes, f"hashcat 无法启动：{exc}")
    version = ""
    match = re.search(r"v(\d+\.\d+\.\d+)", output)
    if match:
        version = match.group(1)
    if code != 0 or not version:
        return "", (), (*host_notes, "hashcat 版本读取失败，请确认文件可执行。")
    from .gpu_backend import GpuBackendPolicy
    from modules.config_services.capture_settings_manager import CaptureSettingsManager
    options = CaptureSettingsManager.normalize_gpu_settings(settings or {})
    policy = GpuBackendPolicy(options["use_cuda"])
    warnings = list(host_notes)
    try:
        devices = policy.prepare(exe, cancel_event, lambda text, _level: warnings.append(text))
    except (OSError, RuntimeError, ValueError) as exc:
        return version, (), (*warnings, f"设备列表读取失败：{exc}")
    warnings.append(f"实际 GPU 后端：{'CUDA' if policy.use_cuda else 'OpenCL'}；仅列出该后端的 GPU。")
    warnings.append(
        "设备枚举成功；CUDA 初始化警告后仍可回退 OpenCL，警告本身不代表任务失败。\n"
        f"hashcat 设备探测退出码：{policy.probe_exit_code}。\n"
        "探测原文：\n" + policy.probe_text.strip())
    return version, devices, tuple(warnings)


def _parse_devices(text):
    """解析 hashcat -I 输出的 Backend Device 列表。"""

    records = []
    current_backend = ""
    current_vendor = ""
    current = None
    for line in str(text or "").splitlines():
        stripped = line.strip()
        backend = re.match(r"(?:Backend:\s*|)(CUDA|HIP|OpenCL|Metal)(?:\s+Info|\s+Platform\s+ID|$)", stripped, re.IGNORECASE)
        if backend:
            current_backend = backend.group(1).strip()
            current_vendor = ""
            current = None
            continue
        match = re.match(r"Backend Device(?:\s+ID)?\s*#(\d+)(.*)", stripped, re.IGNORECASE)
        if match:
            current = {"device_id": str(int(match.group(1))), "backend": current_backend, "vendor": current_vendor,
                       "name": "", "kind": "unknown"}
            tail = match.group(2)
            if tail.lstrip().startswith(":"):
                current["name"] = tail.split(":", 1)[1].strip()
            records.append(current)
            continue
        if current is None:
            vendor = re.match(r"Vendor\.*\s*:\s*(.+)", stripped, re.I)
            if vendor:
                current_vendor = vendor[1].strip()
        if current is not None:
            field = re.match(r"(Type|Name|Memory\.Total|PCI\.Addr\.BDF|Vendor)\.*\s*:\s*(.+)", stripped, re.IGNORECASE)
            if field:
                key, value = field.groups()
                if key.lower() == "name":
                    current["name"] = value.strip()
                elif key.lower() == "type":
                    current["kind"] = "cpu" if "CPU" in value.upper() else "gpu" if "GPU" in value.upper() else "unknown"
                elif key.lower() == "pci.addr.bdf":
                    current["pci_address"] = value.strip()
                elif key.lower() == "vendor":
                    current["vendor"] = value.strip()
                else:
                    memory = re.match(r"([\d.]+)\s*(MB|GB|MiB|GiB)\b", value, re.I)
                    if memory:
                        current["memory_mb"] = float(memory[1]) * (1024 if memory[2].lower().startswith("g") else 1)
    for item in records:
        if item["kind"] == "unknown" and item["backend"].upper() in {"CUDA", "HIP", "METAL"}:
            item["kind"] = "gpu"
    return tuple(CrackDevice(**item) for item in records if item["name"])


__all__ = ["probe_hashcat"]
