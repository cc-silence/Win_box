"""导入、设备检测与基准任务的可取消线程边界。"""

from threading import Event, Thread

from PySide6.QtCore import QObject, Signal

from .device_probe import probe_hashcat
from .hash_import import import_handshake_files


class CrackBackgroundJob(QObject):
    """独立持有信号直到线程退出；服务销毁后 Qt 自动断开接收槽。"""

    completed = Signal(object)

    def __init__(self, kind, arguments):
        super().__init__()
        self.kind = kind
        self.arguments = arguments
        self.cancel = Event()
        self.result = None
        self.error = ""
        self.thread = None

    def start(self):
        """启动一次后台操作；启动异常由调用方恢复忙碌状态。"""
        self.thread = Thread(target=self._run, daemon=True, name="WinBoxCrackBackground")
        self.thread.start()

    def _run(self):
        try:
            if self.cancel.is_set():
                return
            if self.kind == "import":
                self.result = import_handshake_files(*self.arguments[:5], cancel_event=self.cancel,
                    unverified_captures=self.arguments[5] if len(self.arguments) > 5 else None,
                    history_identities=self.arguments[6] if len(self.arguments) > 6 else ())
            elif self.kind == "probe":
                if len(self.arguments) > 1 and self.arguments[1] == "cpu":
                    from .native_cpu_runner import benchmark_cpu, worker_count
                    from .models import CrackDevice
                    benchmark_cpu(self.arguments[2], self.cancel, seconds=0.05)
                    count = worker_count(self.arguments[2])
                    self.result = ("", (CrackDevice("native-cpu", "本机 CPU", "cpu", "OpenSSL"),),
                        (f"本机 CPU 后端自检通过，{count} 个并行工作线程；无需 Hashcat 或 OpenCL。仅支持字典、PMKID 和准确 M2 的 WPA1/WPA2；不支持掩码、nonce 修正及版本 3。",))
                else:
                    self.result = probe_hashcat(self.arguments[0], cancel_event=self.cancel,
                        settings=self.arguments[1] if len(self.arguments) > 1 else {})
            elif self.kind == "power":
                from modules.platform_services.windows_power import perform_power_action
                options = {"shutdown_delay": 0} if self.arguments == ("shutdown",) else {}
                self.result = perform_power_action(*self.arguments, cancel_event=self.cancel, **options)
            else:
                if len(self.arguments) > 1 and self.arguments[1] == "cpu":
                    from .native_cpu_runner import benchmark_cpu
                    self.result = benchmark_cpu(self.arguments[2], self.cancel)
                else:
                    from .gpu_backend import benchmark_gpu
                    self.result = benchmark_gpu(self.arguments[0], self.arguments[1], self.cancel)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self.completed.emit(self)
