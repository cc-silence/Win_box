"""后台只读本机 CPU 品牌字符串和 Windows 版本，不启动 shell 或修改系统。"""

from dataclasses import dataclass
import sys
import time

from .runtime import is_windows
from .system_architecture import current_system_architecture


def cpu_model_name():
    """读取本机 CPU 型号供计算状态展示，不触发平台命令或完整设备探测。"""
    if sys.platform != "win32":
        return ""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            value = winreg.QueryValueEx(key, "ProcessorNameString")[0]
        return " ".join(value.split()) if isinstance(value, str) else ""
    except OSError:
        return ""


@dataclass(frozen=True)
class WindowsComputeHost:
    """保存本机硬件/系统事实及读取失败原因，不表示 OpenCL 可用。"""

    cpu_model: str = ""
    cpu_vendor: str = ""
    windows_version: str = ""
    architecture: str = "unknown"
    errors: tuple = ()


def probe_windows_compute_host(cancel_event=None, timeout=3):
    """读取固定数量的本地注册表值与系统 API；返回事实，失败字段保持未知。

    仅供后台调用。原生本地查询无外部进程或网络等待，查询间检查取消和期限；
    不使用可能等待 WMI 服务的 COM 查询，所有注册表句柄均随上下文释放。
    """

    deadline = time.monotonic() + timeout

    def check():
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("本机 CPU/Windows 检测已取消。")
        if time.monotonic() >= deadline:
            raise TimeoutError("本机 CPU/Windows 检测超时，请重新检测设备。")

    check()
    if not is_windows():
        return WindowsComputeHost(errors=("CPU/Windows 检测仅支持 Windows 本机。",))
    import winreg

    errors = []

    def read_values(path, names):
        values = {}
        check()
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                for name in names:
                    check()
                    try:
                        value = winreg.QueryValueEx(key, name)[0]
                        if not isinstance(value, (str, int)) or not str(value).strip():
                            raise ValueError("值为空或类型无效")
                        values[name] = " ".join(str(value).split())
                    except (OSError, ValueError) as exc:
                        errors.append(f"读取 {name} 失败：{exc}；请检查本机注册表读取权限并重新检测。")
        except OSError as exc:
            errors.append(f"读取 HKLM\\{path} 失败：{exc}；请检查本机注册表读取权限并重新检测。")
        check()
        return values

    cpu = read_values(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                      ("ProcessorNameString", "VendorIdentifier"))
    os_info = read_values(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion",
                          ("ProductName", "DisplayVersion", "CurrentBuildNumber", "UBR"))
    product = os_info.get("ProductName", "Windows（版本名称未知）")
    build = os_info.get("CurrentBuildNumber", "")
    try:
        version = sys.getwindowsversion()
        build = str(version.build)
        # Windows 11 的 ProductName 可能仍写 Windows 10；Server 不套用桌面名称。
        if version.major == 10 and version.product_type == 1:
            product = product.replace("Windows 10", "Windows 11") if version.build >= 22000 else product
    except (AttributeError, OSError) as exc:
        errors.append(f"读取 Windows 系统版本 API 失败：{exc}；请重新检测设备。")
    revision = os_info.get("UBR", "")
    description = f"{product} {os_info.get('DisplayVersion', '发行版本未知')} (Build {build or '未知'}{'.' + revision if revision else ''})"
    architecture = current_system_architecture()
    if architecture == "unknown":
        errors.append("Windows 系统架构读取失败；请核对系统信息后重新检测。")
    check()
    return WindowsComputeHost(cpu.get("ProcessorNameString", ""), cpu.get("VendorIdentifier", ""),
                              description, architecture, tuple(errors))
