"""主窗口非当前页面的空闲释放协调器。

只管理设置、更新和常用设置这类可按需重建的页面；不管理软件下载主页、常驻快捷命令
或仍有后台任务的页面。页面实际能否释放由 MainWindow 的回调决定。
"""

from PySide6.QtCore import QObject, QTimer


class PageIdleReclaimer(QObject):
    """在页面离开后延迟请求释放其界面对象。

    参数：can_release(key) 返回指定页面当前是否可安全释放；release(key) 真正销毁页面。
    返回值：无。
    副作用：维护每类页面的单次计时器，不直接持有或删除 QWidget。
    调用限制：调用方在页面激活时必须调用 activate，在离开页面时调用 deactivate；否则
    计时器无法正确反映页面是否仍在使用。
    """

    def __init__(self, can_release, release, delay_ms=15 * 60 * 1000, parent=None):
        super().__init__(parent)
        self._can_release = can_release
        self._release = release
        self._delay_ms = delay_ms
        self._timers = {}

    def activate(self, key):
        """取消指定页面的空闲释放倒计时。"""
        timer = self._timers.get(key)
        if timer is not None:
            timer.stop()

    def deactivate(self, key):
        """在指定页面离开后启动一次空闲释放倒计时。"""
        timer = self._timer_for(key)
        timer.start(self._delay_ms)

    def stop_all(self):
        """停止全部页面空闲计时，供主窗口释放或退出前调用。"""
        for timer in self._timers.values():
            timer.stop()

    def _timer_for(self, key):
        timer = self._timers.get(key)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda page_key=key: self._on_timeout(page_key))
            self._timers[key] = timer
        return timer

    def _on_timeout(self, key):
        """倒计时结束后再次确认页面仍安全，避免切回页面或任务启动时误删。"""
        if self._can_release(key):
            self._release(key)
