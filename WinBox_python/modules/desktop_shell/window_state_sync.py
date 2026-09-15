"""无边框主窗口的状态同步；不拦截系统命令，不新增轮询。"""

from PySide6.QtCore import QEvent, QObject


class WindowStateSync(QObject):
    """由窗口持有，真实状态变化后同步自定义控件，随窗口销毁释放。"""

    def __init__(self, window, sync):
        super().__init__(window)
        self._sync = sync
        window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.WindowStateChange:
            self._sync(watched)
        return False
