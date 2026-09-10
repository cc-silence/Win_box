"""导入、设备检测与基准任务的可取消线程边界。"""

from threading import Event, Thread

from PySide6.QtCore import QObject, Signal

from .device_probe import _run_capture, probe_hashcat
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
                self.result = import_handshake_files(*self.arguments, cancel_event=self.cancel)
            elif self.kind == "probe":
                self.result = probe_hashcat(*self.arguments, cancel_event=self.cancel)
            elif self.kind == "power":
                from modules.platform_services.windows_power import perform_power_action
                self.result = perform_power_action(*self.arguments)
            else:
                self.result = _run_capture(
                    self.arguments[0], ["-b", "-m", "22000", "--quiet"],
                    self.cancel, timeout=300)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self.completed.emit(self)
