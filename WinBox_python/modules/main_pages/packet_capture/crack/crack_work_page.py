"""跑包工作页：状态格、目标列表、进度、猜测行、信息窗与右侧工具栏。"""

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSplitter, QVBoxLayout, QWidget

from modules.main_pages.packet_capture.openwrt.task_progress import CaptureTaskProgress
from .crack_target_table import CrackTargetTable
from .crack_tool_panel import CrackToolPanel


def _format_hs(value):
    """把 H/s 换成 kH/s、MH/s 等易读单位。"""

    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    for unit in ("H/s", "kH/s", "MH/s", "GH/s"):
        if number < 1000 or unit == "GH/s":
            return f"{number:.1f} {unit}"
        number /= 1000.0
    return f"{number:.1f} GH/s"


def _format_duration(seconds):
    """把秒换成 x时x分/x分x秒/x秒。"""

    total = max(0, int(seconds or 0))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}时{minutes:02d}分"
    if minutes:
        return f"{minutes}分{secs:02d}秒"
    return f"{secs}秒"


class CrackWorkPage(QWidget):
    """跑包工作区：目标表、下方状态格与进度，底部信息窗口。

    页面只发 actionRequested（import/start/pause/resume/stop/clear/
    open_output_dir）与目标管理信号；启停逻辑由 PacketCapturePage 转交
    CrackService，不直接持有进程。
    """

    actionRequested = Signal(str)
    deleteTargets = Signal(object)
    retryTargets = Signal(object)
    clearFinished = Signal()

    def __init__(self, service, info_panel=None, parent=None):
        super().__init__(parent)
        self.service = service
        self.setObjectName("crackWorkPage")
        self._avg_key = None
        self._avg_base_time = 0.0
        self._avg_base_current = 0
        self._avg_value = 0.0
        self._rendered_targets = None
        self._rendered_busy = None
        self._secrets = {}
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        left_splitter = QSplitter(Qt.Vertical, self)
        left_splitter.setObjectName("captureContentSplitter")
        left_splitter.setChildrenCollapsible(False)
        left_splitter.setHandleWidth(5)
        upper_panel = QWidget(left_splitter)
        upper_panel.setObjectName("crackCaptureUpperPanel")
        upper_layout = QVBoxLayout(upper_panel)
        upper_layout.setContentsMargins(0, 0, 0, 0)
        upper_layout.setSpacing(4)
        self.status_grid, self._status_values = self._build_status_grid(upper_panel)
        self.targets = CrackTargetTable(upper_panel)
        self.progress = CaptureTaskProgress(upper_panel)
        self.guess_label = QLabel("", upper_panel)
        self.guess_label.setObjectName("captureDescription")
        self.guess_label.setWordWrap(True)
        self.hw_label = QLabel("", upper_panel)
        self.hw_label.setObjectName("captureDescription")
        self.hw_label.setWordWrap(True)
        # 中间不再留弹性空白：表格吃掉全部剩余高度，进度钉在表格区最下方。
        upper_layout.addWidget(self.targets, 1)
        upper_layout.addWidget(self.status_grid)
        upper_layout.addWidget(self.progress)
        upper_layout.addWidget(self.guess_label)
        upper_layout.addWidget(self.hw_label)
        left_splitter.addWidget(upper_panel)
        if info_panel is not None:
            left_splitter.addWidget(info_panel)
            left_splitter.setStretchFactor(0, 4)
            left_splitter.setStretchFactor(1, 1)
            left_splitter.setSizes([500, 110])
        root.addWidget(left_splitter, 3)
        self.tools = CrackToolPanel(parent=self)
        self.tools.setMinimumWidth(176)
        self.tools.setMaximumWidth(186)
        root.addWidget(self.tools, 1)
        self.tools.actionRequested.connect(self.actionRequested)
        self.targets.deleteRequested.connect(self.deleteTargets)
        self.targets.retryRequested.connect(self.retryTargets)
        self.targets.clearFinishedRequested.connect(self.clearFinished)
        self.targets.checkedChanged.connect(service.set_target_selected)
        service.snapshotChanged.connect(self.apply_snapshot)
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._tick_elapsed)
        self._tick_timer.start()
        self.apply_snapshot(service.snapshot)

    @staticmethod
    def _field_label(text, parent):
        label = QLabel(text, parent)
        label.setObjectName("captureToolFieldLabel")
        return label

    def _build_status_grid(self, parent):
        """创建表格下方状态格；返回值 (widget, {key: value_label})。"""

        box = QWidget(parent)
        box.setObjectName("crackStatusBox")
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 2, 0, 2)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(2)
        values = {}
        cells = [
            ("全部字典", "total"), ("剩余字典", "remain"), ("已用时间", "elapsed"),
            ("剩余时间", "eta"), ("当前速度", "speed"), ("平均速度", "avg"),
        ]
        for index, (name, key) in enumerate(cells):
            row, column = divmod(index, 3)
            grid.addWidget(self._field_label(name, box), row, column * 2)
            value = QLabel("—", box)
            value.setObjectName("captureDescription")
            grid.addWidget(value, row, column * 2 + 1)
            values[key] = value
        grid.addWidget(self._field_label("最后密码", box), 2, 0)
        last = QLabel("—", box)
        last.setObjectName("captureDescription")
        last.setWordWrap(True)
        grid.addWidget(last, 2, 1, 1, 5)
        values["last"] = last
        return box, values

    def apply_snapshot(self, snapshot):
        """从跑包快照刷新状态格、列表、进度、猜测与按钮状态；密码按需取数。"""

        if snapshot.targets != self._rendered_targets:
            self._secrets = {
                target.hash_file: self.service.password_for_display(target)
                for target in snapshot.targets
            }
        busy = self.service.is_busy
        if snapshot.targets != self._rendered_targets or busy != self._rendered_busy:
            self.targets.set_targets(snapshot.targets, self._secrets, busy)
            self._rendered_targets = snapshot.targets
            self._rendered_busy = busy
        self.progress.apply_progress(snapshot.progress, snapshot.task_state)
        guess = (snapshot.progress.guess or "").strip()
        self.guess_label.setText(f"正在尝试：{guess}" if guess else "")
        self.guess_label.setVisible(bool(guess))
        hw = (snapshot.progress.hw or "").strip()
        self.hw_label.setText(f"设备：{hw}" if hw else "")
        self.hw_label.setVisible(bool(hw))
        self._refresh_status(snapshot, self._secrets)
        self.tools.set_state(
            snapshot.task_state,
            paused=snapshot.task_state == "paused",
            has_targets=bool(snapshot.targets),
            has_result=snapshot.found_count > 0
            or any(item.status == "cracked" for item in snapshot.targets),
        )

    def showEvent(self, event):
        """重新显示时重读结果，进度事件只更新任务字段。"""
        super().showEvent(event)
        self._rendered_targets = None
        self.apply_snapshot(self.service.snapshot)

    def _refresh_status(self, snapshot, secrets):
        """刷新状态格；平均速度按当前任务累计，本任务内不清零。"""

        busy = snapshot.task_state in {"starting", "running", "paused", "stopping"}
        progress = snapshot.progress
        total = max(0, int(progress.job_total or 0))
        index = max(0, int(progress.job_index or 0))
        values = self._status_values
        values["total"].setText(str(total) if busy and total else "—")
        values["remain"].setText(str(max(0, total - index)) if busy and total else "—")
        values["eta"].setText(progress.eta if busy and progress.eta else "—")
        values["speed"].setText(progress.speed if busy and progress.speed else "—")
        self._update_average(snapshot)
        values["avg"].setText(_format_hs(self._avg_value) if busy and self._avg_value > 0 else "—")
        last_password = ""
        if snapshot.last_cracked_file:
            last_password = secrets.get(snapshot.last_cracked_file, "")
        values["last"].setText(last_password if last_password else "—")
        self._tick_elapsed()

    def _update_average(self, snapshot):
        """按同一目标同一任务累计已试数/耗时；换任务重置。"""

        progress = snapshot.progress
        key = (snapshot.current_index, progress.job_text)
        now = time.monotonic()
        if key != self._avg_key:
            self._avg_key = key
            self._avg_base_time = now
            self._avg_base_current = max(0, int(progress.current or 0))
            self._avg_value = 0.0
            return
        elapsed = now - self._avg_base_time
        if elapsed >= 1.0:
            done = max(0, int(progress.current or 0)) - self._avg_base_current
            if done > 0:
                self._avg_value = done / elapsed

    def _tick_elapsed(self):
        """每秒刷新已用时间；任务结束自动归零。"""

        snapshot = self.service.snapshot
        busy = snapshot.task_state in {"starting", "running", "paused", "stopping"}
        if busy and snapshot.started_at:
            self._status_values["elapsed"].setText(
                _format_duration(time.monotonic() - snapshot.started_at))
        else:
            self._status_values["elapsed"].setText("—")


__all__ = ["CrackWorkPage"]
