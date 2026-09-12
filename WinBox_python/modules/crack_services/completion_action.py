"""常驻服务拥有的完成倒计时；结果窗口不占用队列或页面生命周期。"""

import math
import time

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtWidgets import QApplication, QLabel

from modules.common_widgets.common_dialogs import MessageDialog


class CompletionAction(QObject):
    """主线程固定截止时间协调器；取消即销毁窗口，到期只提交一次后台动作。"""

    LABELS = {"sleep": "睡眠", "hibernate": "休眠", "shutdown": "关机"}

    def __init__(self, service, clock=time.monotonic):
        super().__init__(service)
        self.service = service
        self.clock = clock
        self.deadline = None
        self.generation = None
        self.completed_generation = None
        self.dialog = None
        self.results = set()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.tick)
        service.snapshotChanged.connect(self._activity_changed)
        service.destroyed.connect(self.shutdown)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

    def _eligible(self):
        service = self.service
        return (not service._shutting_down and not service.has_activity
                and not service._state_error and not service._write_failures
                and not service.snapshot.last_error
                and self.generation == service._task_generation)

    def _activity_changed(self, _snapshot):
        if self.deadline is not None and not self._eligible():
            self.cancel()

    def start(self, action):
        """自然完成后调用；同一任务代次不能重置或重复启动倒计时。"""
        generation = self.service._task_generation
        if self.completed_generation == generation:
            return
        self.cancel()
        self.completed_generation = generation
        self.generation = generation
        if action not in self.LABELS or not self._eligible():
            return
        if not isinstance(QApplication.instance(), QApplication):
            self.service.messageGenerated.emit("无法显示完成倒计时，已跳过电源动作。", "error")
            return
        # 顶层窗口由本协调器持有，绝不把可回收的页面作为 Qt 父对象。
        self.dialog = MessageDialog("跑包完成后", "", button_text="取消操作")
        self.dialog.setWindowModality(Qt.NonModal)
        self.dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.dialog.setAttribute(Qt.WA_QuitOnClose, False)
        self.dialog.finished.connect(self.cancel)
        self.deadline = self.clock() + 30.0
        self.preferences_changed(action)
        self.dialog.show()
        self.dialog.raise_()
        self.timer.start()

    def preferences_changed(self, action):
        """实时选择只改文字；无操作取消，不重置原截止时间。"""
        if self.deadline is None:
            return
        if action not in self.LABELS:
            self.cancel()
            return
        remaining = max(0, math.ceil(self.deadline - self.clock()))
        label = self.dialog.findChild(QLabel, "settingsHint")
        label.setText(f"将在 {remaining} 秒后{self.LABELS[action]}。可取消；修改完成后动作不会重新计时。")

    def tick(self):
        """QTimer 只唤醒界面；实际剩余时间与到期判断使用单调时钟。"""
        if self.deadline is None:
            return
        if not self._eligible():
            self.cancel()
            return
        try:
            action = self.service._current_preferences().get("after_action", "none")
        except Exception as exc:
            self.cancel()
            self.service.messageGenerated.emit(f"无法读取最新完成后设置，已取消电源动作：{exc}", "error")
            return
        self.preferences_changed(action)
        if self.deadline is None or self.clock() < self.deadline:
            return
        eligible = self._eligible()
        self.cancel()
        if eligible and self.service._start_background("power", (action,)):
            # 电源任务也递增槽代次；它的结束不能让旧队列终局再次计时。
            self.completed_generation = self.service._task_generation

    def cancel(self, *_):
        """停止计时并关闭窗口；清空句柄先于 finished 重入，永不执行动作。"""
        active = self.deadline is not None
        self.deadline = None
        self.generation = None
        self.timer.stop()
        dialog, self.dialog = self.dialog, None
        if dialog is not None:
            dialog.close()
            dialog.deleteLater()
        return active

    def show_result(self, dialog):
        """接管非模态结果窗引用；关闭清除明文，页面释放不影响倒计时。"""
        dialog.setWindowModality(Qt.NonModal)
        dialog.setAttribute(Qt.WA_QuitOnClose, False)
        self.results.add(dialog)
        dialog.finished.connect(self._result_closed)
        dialog.show()

    def _result_closed(self, _result):
        dialog = self.sender()
        self.results.discard(dialog)
        if hasattr(dialog, "password_edit"):
            dialog.password_edit.clear()
        dialog.deleteLater()

    def shutdown(self, *_):
        """应用退出先撤销倒计时，再释放所有结果窗口中的明文。"""
        self.cancel()
        for dialog in tuple(self.results):
            dialog.close()
