"""抓包服务通用后台 worker。"""

from PySide6.QtCore import QObject, Signal, Slot


class CaptureTaskWorker(QObject):
    """在 QThread 中执行一个已完成主线程确认的普通可调用对象。

    参数：operation 接收 cancel_event 并返回普通 Python 结果；启用进度时还接收 progress
    回调。信号：succeeded 返回结果，progressChanged 返回普通模型，failed 返回用户摘要
    和详细诊断，finished 保证始终发出。
    副作用：operation 可能执行 SSH、文件或远端操作；本类禁止创建 QWidget/QDialog。
    """

    succeeded = Signal(object)
    failed = Signal(str, str)
    progressChanged = Signal(object)
    finished = Signal()

    def __init__(self, operation, cancel_event, progress_enabled=False, parent=None):
        """保存后台操作和取消事件；progress_enabled 决定是否传入线程安全进度回调。"""

        super().__init__(parent)
        self.operation = operation
        self.cancel_event = cancel_event
        self.progress_enabled = bool(progress_enabled)

    @Slot()
    def run(self):
        """执行任务并保证任何路径都会发出 finished。"""

        try:
            if self.progress_enabled:
                result = self.operation(self.cancel_event, self.progressChanged.emit)
            else:
                result = self.operation(self.cancel_event)
            self.succeeded.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__, repr(exc))
        finally:
            self.finished.emit()
