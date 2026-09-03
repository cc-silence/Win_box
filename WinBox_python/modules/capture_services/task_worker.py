"""抓包服务通用后台 worker。"""

from PySide6.QtCore import QObject, Signal, Slot


class CaptureTaskWorker(QObject):
    """在 QThread 中执行一个已完成主线程确认的普通可调用对象。

    参数：operation 接收 cancel_event 并返回普通 Python 结果；cancel_event 由任务控制器创建。
    信号：succeeded 返回结果，failed 返回用户摘要和详细诊断，finished 保证始终发出。
    副作用：operation 可能执行 SSH、文件或远端操作；本类禁止创建 QWidget/QDialog。
    """

    succeeded = Signal(object)
    failed = Signal(str, str)
    finished = Signal()

    def __init__(self, operation, cancel_event, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.cancel_event = cancel_event

    @Slot()
    def run(self):
        """执行任务并保证任何路径都会发出 finished。"""

        try:
            self.succeeded.emit(self.operation(self.cancel_event))
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__, repr(exc))
        finally:
            self.finished.emit()
