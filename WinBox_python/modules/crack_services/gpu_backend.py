"""GPU 后端策略：统一参数、物理选卡和任务内单次 OpenCL 回退。"""

import re


def backend_arguments(use_cuda=False, *, cpu_only=False, device_ids=()):
    """返回枚举和执行共用参数；GPU 不准入 CPU，编号必须来自同策略枚举。"""
    args = ["-D", "1" if cpu_only else "2", "--backend-ignore-hip"]
    args.append("--backend-ignore-opencl" if use_cuda and not cpu_only else "--backend-ignore-cuda")
    if device_ids and not cpu_only:
        if any(not re.fullmatch(r"[1-9][0-9]*", str(value)) for value in device_ids):
            raise ValueError("GPU 设备编号无效，请重新检测并选择显卡。")
        args.extend(["-d", ",".join(device_ids)])
    return args


def cuda_fallback_forbidden(text):
    """识别禁止回退的故障；执行器跨全部输出保留此事实，不受最近行数截断影响。"""
    return bool(re.search(r"out of memory|not enough.*memory|insufficient.*memory|CUDA_ERROR_OUT_OF_MEMORY|"
                 r"permission denied|access denied|no such file|temperature.*(?:abort|exceed)|"
                 r"watchdog.*abort|illegal.address|launch.failed|(?:failed|unable) to (?:open|read|write) (?:file|dictionary)|"
                 r"token length exception|signature unmatched|separator unmatched|no hashes loaded|\bCRC\b|corrupt", str(text or ""), re.I))


def cuda_failure_exit(code):
    """只准入错误退出码；穷尽、主动中止、检查点退出和运行时限均不算 CUDA 故障。"""
    return code < 0 or code == 255 or code >= 0x80000000


def cuda_initialization_error(text):
    """只识别 CUDA 环境初始化缺失；混有内存、温控或文件错误时禁止自动切换。"""
    text = str(text or "")
    if cuda_fallback_forbidden(text):
        return False
    return bool(re.search(
        r"failed to (?:initialize|initialise|load) (?:the )?(?:NVIDIA )?(?:RTC|NVRTC|CUDA)(?: library| runtime| driver)|"
        r"(?:cannot|could not|unable to) (?:load|open|find) .*?(?:nvrtc|nvcuda|cuda\.dll)|"
        r"cuInit\(\)(?:\s*[:=]|\s+)(?:.*(?:fail|error)|\s*[1-9]\d*|\s*no CUDA-capable device is detected)|"
        r"CUDA_ERROR_(?:NO_DEVICE|INSUFFICIENT_DRIVER|SYSTEM_DRIVER_MISMATCH|NOT_INITIALIZED)|"
        r"(?:nvrtc|nvcuda).*?(?:library not found|failed to load)", text, re.I))


def physical_device_key(device):
    """以规范 PCI BDF 和厂商确认物理显卡；信息缺失返回空串，禁止猜测同名卡。"""
    match = re.fullmatch(r"(?:([0-9a-f]{4}):)?([0-9a-f]{2}):([0-9a-f]{2})\.([0-7])", device.pci_address.lower())
    vendor = (device.vendor + " " + device.name + " " + device.backend).lower()
    vendor = next((name for name, pattern in (("nvidia", r"nvidia|cuda"), ("amd", r"\bamd\b|advanced micro|\bhip\b"),
                                              ("intel", r"intel")) if re.search(pattern, vendor)), "")
    if not match or not vendor:
        return ""
    return f"{match[1] or '0000'}:{match[2]}:{match[3]}.{match[4]}|{vendor}"


class GpuBackendPolicy:
    """一个任务持有的实际后端；不改持久偏好，跨队列目标保留本次回退决定。"""

    def __init__(self, use_cuda=False, identity="", selected=False):
        self.use_cuda = bool(use_cuda)
        self.identity = identity
        self.selected = bool(selected or identity)
        self.fell_back = False
        self.devices = ()
        self.device_ids = ()
        self.diagnostics = []
        self.probe_text = ""
        self.probe_exit_code = None

    def enumerate(self, exe, cancel):
        """按当前策略读取清单，返回退出码、GPU 和原文；不启动基准或破解。"""
        from .device_probe import _parse_devices, _run_capture
        if cancel is not None and cancel.is_set():
            raise InterruptedError("设备操作已取消。")
        code, text = _run_capture(exe, ["-I", *backend_arguments(self.use_cuda)], cancel)
        self.probe_exit_code = code
        backend = "cuda" if self.use_cuda else "opencl"
        devices = tuple(d for d in _parse_devices(text) if d.kind == "gpu" and d.backend.lower() == backend)
        return code, devices, text

    def prepare(self, exe, cancel, message):
        """重探后绑定选择；CUDA 环境不可用才回退，无法确认所选物理卡则拒绝。"""
        if self.use_cuda and self.selected and self.identity.endswith(("|amd", "|intel")):
            return self.fallback(exe, cancel, message, "所选 AMD/Intel 显卡不支持 CUDA，将核对同一显卡的 OpenCL 后端。")
        code, devices, text = self.enumerate(exe, cancel)
        self.probe_text = text
        if cancel is not None and cancel.is_set():
            raise InterruptedError("设备操作已取消。")
        if self.use_cuda and not cuda_fallback_forbidden(text) and (((code == 0 or cuda_failure_exit(code)) and cuda_initialization_error(text))
                or (not devices and (code == 0 or (cuda_failure_exit(code) and re.search(
                    r"no (?:devices (?:found|left)|(?:OpenCL,?\s*(?:HIP\s+or\s+)?)?CUDA compatible platform)", text, re.I))))):
            return self.fallback(exe, cancel, message, f"CUDA 设备不可用（退出码 {code}）：\n{text}")
        if code != 0 or not devices:
            if re.search(r"unknown option|unrecognized option|invalid argument specified", text, re.I):
                raise RuntimeError(f"Hashcat 调用参数不兼容（退出码 {code}）：\n{text}\n"
                                   "请更新完整 WinBox 发布包并核对 Hashcat 版本；这不是显卡驱动检测结果。")
            raise RuntimeError(f"{'CUDA' if self.use_cuda else 'OpenCL'} GPU 探测失败（退出码 {code}）：\n{text}\n请核对驱动并重新检测设备。")
        self.devices = devices
        if self.selected:
            matches = [d for d in devices if self.identity and physical_device_key(d) == self.identity]
            if len(matches) != 1:
                raise ValueError("无法唯一确认所选物理 GPU（PCI BDF/厂商缺失或不匹配）；不会改用其他显卡。请重新检测并选择设备。")
            self.device_ids = (matches[0].device_id,)
        else:
            # 自动语义与页面一致；明确固定本次枚举的第一块 GPU。
            self.device_ids = (devices[0].device_id,)
        return devices

    def fallback(self, exe, cancel, message, reason):
        """每任务最多切换一次；通知和重探前后检查取消，保留两后端诊断。"""
        if cancel is not None and cancel.is_set():
            raise InterruptedError("后端切换已取消。")
        if not self.use_cuda or self.fell_back:
            raise RuntimeError("本次 OpenCL 回退已使用，不能再次自动切换。")
        self.use_cuda, self.fell_back = False, True
        self.diagnostics.append(reason)
        message(reason + "\n正在切换 OpenCL，仅自动回退一次。CUDA 检查点不跨后端恢复；"
                "当前未完成字典/掩码从兼容 OpenCL 检查点或起点重跑，可能重复部分进度；已完成记录和结果保留。", "warning")
        if cancel is not None and cancel.is_set():
            raise InterruptedError("后端切换已取消。")
        try:
            return self.prepare(exe, cancel, message)
        except InterruptedError:
            raise
        except (OSError, RuntimeError, ValueError) as exc:
            raise RuntimeError(reason + f"\nOpenCL 回退失败：{exc}") from exc

    def bind(self, plan):
        """将已核实实际策略同步到当前计划，保留用户偏好在任务外。"""
        plan.use_cuda = self.use_cuda
        plan.device_ids = self.device_ids
        plan.devices = self.devices


def benchmark_gpu(exe, settings, cancel):
    """按冻结选择执行基准；初始化失败后清理短进程，再进行一次同物理卡回退。"""
    from modules.config_services.capture_settings_manager import CaptureSettingsManager
    from .device_probe import _run_capture
    options = CaptureSettingsManager.normalize_gpu_settings(settings or {})
    policy = GpuBackendPolicy(options["use_cuda"], options["gpu_identity"], bool(options["gpu_device"]))
    notes = []
    message = lambda text, _level: notes.append(text)
    policy.prepare(exe, cancel, message)
    args = ["-b", "-m", "22000", "--quiet", "-w", str(CaptureSettingsManager._clamp_int(settings.get("workload"), 1, 4, 3))]
    code, text = _run_capture(exe, [*args, *backend_arguments(policy.use_cuda, device_ids=policy.device_ids)], cancel, timeout=300)
    if cuda_failure_exit(code) and policy.use_cuda and cuda_initialization_error(text) and not cancel.is_set():
        policy.fallback(exe, cancel, message, f"CUDA 基准失败（{code}）：\n{text}")
        if cancel.is_set():
            raise InterruptedError()
        code, text = _run_capture(exe, [*args, *backend_arguments(False, device_ids=policy.device_ids)], cancel, timeout=300)
    return code, "\n".join((*notes, f"实际 GPU 后端：{'CUDA' if policy.use_cuda else 'OpenCL'}", text))


__all__ = ["GpuBackendPolicy", "backend_arguments", "cuda_initialization_error", "physical_device_key"]
