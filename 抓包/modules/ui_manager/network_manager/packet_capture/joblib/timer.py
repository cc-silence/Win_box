__all__ = [
    'TimerThread',
    'TimerWork',
]
from PySide6.QtCore import QObject, QThread, QTimer


class TimerThread(QThread):
    def __init__(self, work, interval, parent=None):
        super(TimerThread, self).__init__(parent)
        self.work = work
        self.interval = interval
        work.moveToThread(self)

    def run(self) -> None:
        timer = QTimer()
        timer.setInterval(self.interval)
        timer.timeout.connect(self.work.run)
        timer.start()
        self.exec()


class TimerWork(QObject):
    def __init__(self, args=None, kwargs=None, parent=None):
        super(TimerWork, self).__init__(parent)
        self.args = args
        self.kwargs = kwargs

    def run(self):
        args = self.args if self.args else ()
        kwargs = self.kwargs if self.kwargs else {}
        self.work(*args, **kwargs)

    def work(self, *args, **kwargs):
        raise NotImplementedError

