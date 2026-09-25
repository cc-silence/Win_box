"""常驻服务拥有的完成倒计时；结果窗口不占用队列或页面生命周期。"""

import math
import time
import weakref

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtWidgets import QApplication, QLabel
from shiboken6 import isValid

from modules.common_widgets.common_dialogs import MessageDialog


class CompletionAction(QObject):
    """主线程固定截止时间协调器；取消即销毁窗口，到期只提交一次后台动作。"""

    LABELS = {"sleep": "睡眠", "hibernate": "休眠", "shutdown": "关机"}

    def __init__(self, service, clock=time.monotonic):
        super().__init__(service)
        self.service = service
        self.source = "crack"
        self.summary = ""
        self.clock = clock
        self.deadline = None
        self.generation = None
        self.completed_generation = None
        self.dialog = None
        self.results = set()
        self._window_owner = None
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
        if self.source == "wordlist":
            snapshot = service.wordlist_tools.snapshot
            if (snapshot["state"] != "completed" or snapshot["error"]
                    or not (snapshot.get("result") or {}).get("files")
                    or service.wordlist_tools.has_resume):
                return False
        return (not service._shutting_down and not service.has_activity
                and not service._state_error and not service._write_failures
                and not service.snapshot.last_error
                and self.generation == service._task_generation)

    def set_window_owner(self, window):
        """绑定常驻主窗口的弱引用；重建主窗口时同步已有通知，不占有页面生命周期。"""
        self._window_owner = weakref.ref(window) if window is not None else None
        for dialog in (*self.results, *((self.dialog,) if self.dialog is not None else ())):
            self._bind_window_owner(dialog)

    def _bind_window_owner(self, dialog):
        """设置原生窗口归属而非 QObject 父子关系；全局置顶仅由倒计时入口设置。"""
        owner = self._window_owner() if self._window_owner is not None else None
        dialog.winId()
        handle = None
        if owner is not None and isValid(owner):
            owner = owner.window()
            owner.winId()
            handle = owner.windowHandle()
        dialog.windowHandle().setTransientParent(handle)

    def _activity_changed(self, _snapshot):
        if self.deadline is not None and not self._eligible():
            self.cancel()

    def start(self, action, source="crack"):
        """自然完成后调用；同一任务代次不能重置或重复启动倒计时。"""
        generation = self.service._task_generation
        if self.completed_generation == generation:
            return
        self.cancel()
        self.source = source
        self.summary = ""
        if source == "wordlist":
            from .wordlist_summary import skipped_summary
            self.summary = skipped_summary(self.service.wordlist_tools.snapshot.get("result") or {})
        self.completed_generation = generation
        self.generation = generation
        if action not in self.LABELS or not self._eligible():
            return
        if not isinstance(QApplication.instance(), QApplication):
            self.service.messageGenerated.emit("无法显示完成倒计时，已跳过电源动作。", "error")
            return
        # 顶层窗口由本协调器持有，绝不把可回收的页面作为 Qt 父对象。
        owner = self._window_owner() if self._window_owner is not None else None
        parent = owner if owner is not None and isValid(owner) else None
        self.dialog = MessageDialog("字典处理完成后" if source == "wordlist" else "跑包完成后", "", parent, button_text="取消操作")
        self.dialog.setWindowModality(Qt.NonModal)
        self.dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.dialog.setAttribute(Qt.WA_QuitOnClose, False)
        self._bind_window_owner(self.dialog)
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
        completed = "字典处理已完成。\n" + self.summary + "\n\n" if self.source == "wordlist" else ""
        label.setText(completed + f"将在 {remaining} 秒后{self.LABELS[action]}。点击“取消操作”可取消；修改完成后动作不会重新计时。")

    def tick(self):
        """QTimer 只唤醒界面；实际剩余时间与到期判断使用单调时钟。"""
        if self.deadline is None:
            return
        if not self._eligible():
            self.cancel()
            return
        try:
            action = self.service._completion_preference(self.source)
        except Exception as exc:
            self.cancel()
            self.service.messageGenerated.emit(f"无法读取最新完成后设置，已取消电源动作：{exc}", "error")
            return
        self.preferences_changed(action)
        if self.deadline is None or self.clock() < self.deadline:
            return
        eligible = self._eligible()
        source = self.source
        self.cancel()
        options = {"power_source": source} if source != "crack" else {}
        if eligible and self.service._start_background("power", (action,), **options):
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
        self._bind_window_owner(dialog)
        dialog.show()
        dialog.raise_()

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
