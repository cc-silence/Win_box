"""跑包工作页：状态格、目标列表、进度、猜测行、信息窗与右侧工具栏。"""

import time
from dataclasses import replace

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QSplitter, QVBoxLayout, QWidget

from modules.main_pages.packet_capture.openwrt.task_progress import CaptureTaskProgress
from .crack_target_table import CrackTargetTable
from .crack_tool_panel import CrackToolPanel
from modules.capture_services.privacy_mask import mask_text
from modules.crack_services.progress_metrics import format_speed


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
    exportTargets = Signal(object)
    splitterChanged = Signal()

    def __init__(self, service, info_panel=None, parent=None):
        super().__init__(parent)
        self.service = service
        self.setObjectName("crackWorkPage")
        self._rendered_targets = None
        self._rendered_busy = None
        self._secrets = {}
        self._display_hash = ""
        self._active_hash = ""
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        left_splitter = QSplitter(Qt.Vertical, self)
        left_splitter.setObjectName("captureContentSplitter")
        left_splitter.setChildrenCollapsible(False)
        left_splitter.setHandleWidth(5)
        self.left_splitter = left_splitter
        left_splitter.splitterMoved.connect(lambda *_: self.splitterChanged.emit())
        upper_panel = QWidget(left_splitter)
        upper_panel.setObjectName("crackCaptureUpperPanel")
        upper_layout = QVBoxLayout(upper_panel)
        upper_layout.setContentsMargins(0, 0, 0, 0)
        upper_layout.setSpacing(4)
        self.status_grid, self._status_values = self._build_status_grid(upper_panel)
        self.targets = CrackTargetTable(upper_panel)
        self.progress = CaptureTaskProgress(upper_panel)
        self.progress.title_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.progress.layout().setStretch(0, 1)
        self.progress.layout().setStretch(1, 2)
        self.percent_label = QLabel("—", self.progress)
        self.percent_label.setObjectName("captureDescription")
        self.percent_label.setFixedWidth(self.percent_label.fontMetrics().horizontalAdvance("100.00%") + 12)
        self.progress.layout().addWidget(self.percent_label)
        self.guess_label = QLabel("", upper_panel)
        self.guess_label.setObjectName("captureDescription")
        self.guess_label.setTextFormat(Qt.PlainText)
        self.guess_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.device_grid = QWidget(upper_panel)
        device_layout = QGridLayout(self.device_grid)
        device_layout.setContentsMargins(0, 0, 0, 0)
        device_layout.setHorizontalSpacing(12)
        self._device_values = {}
        for index, (key, title) in enumerate((("hw", "设备"), ("temperature", "温度"),
                ("utilization", "利用率"), ("fan", "风扇"), ("core_clock", "核心频率"),
                ("memory_clock", "显存频率"), ("workers", "工作线程"))):
            row, column = divmod(index, 3)
            device_layout.addWidget(self._field_label(title, self.device_grid), row, column * 2)
            label = QLabel("—", self.device_grid)
            label.setObjectName("captureDescription")
            label.setTextFormat(Qt.PlainText)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            device_layout.addWidget(label, row, column * 2 + 1)
            self._device_values[key] = label
        self.hw_label = self._device_values["hw"]
        for column in range(3):
            device_layout.setColumnMinimumWidth(column * 2, 64)
            device_layout.setColumnStretch(column * 2 + 1, 1)
        # 中间不再留弹性空白：表格吃掉全部剩余高度，进度钉在表格区最下方。
        upper_layout.addWidget(self.targets, 1)
        upper_layout.addWidget(self.status_grid)
        upper_layout.addWidget(self.progress)
        upper_layout.addWidget(self.guess_label)
        upper_layout.addWidget(self.device_grid)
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
        self.targets.exportRequested.connect(self.exportTargets)
        self.targets.checkedChanged.connect(service.set_target_selected)
        self.targets.currentCellChanged.connect(self._select_target)
        self.targets.privacyDisplayChanged.connect(self._refresh_privacy)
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
            value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            grid.addWidget(value, row, column * 2 + 1)
            values[key] = value
        grid.addWidget(self._field_label("最后密码", box), 2, 0)
        last = QLabel("—", box)
        last.setObjectName("captureDescription")
        last.setTextFormat(Qt.PlainText)
        last.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        grid.addWidget(last, 2, 1, 1, 5)
        values["last"] = last
        grid.addWidget(self._field_label("当前信号", box), 3, 0)
        target = QLabel("—", box)
        target.setObjectName("captureDescription")
        target.setTextFormat(Qt.PlainText)
        target.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        grid.addWidget(target, 3, 1, 1, 5)
        values["target"] = target
        for column in range(3):
            grid.setColumnMinimumWidth(column * 2, 64)
            grid.setColumnStretch(column * 2 + 1, 1)
        return box, values

    def restore_splitter_sizes(self, sizes):
        """按配置恢复信息窗口高度；非法值回退默认，不抛异常。"""

        try:
            values = [max(40, min(int(value), 2000)) for value in list(sizes or [])[:2]]
        except (TypeError, ValueError):
            values = []
        if len(values) != 2:
            values = [500, 110]
        self.left_splitter.blockSignals(True)
        try:
            self.left_splitter.setSizes(values)
        finally:
            self.left_splitter.blockSignals(False)

    def splitter_sizes(self):
        """返回当前信息窗口分割高度，供配置保存。"""

        try:
            return [int(value) for value in self.left_splitter.sizes()][:2]
        except (RuntimeError, TypeError, ValueError):
            return [500, 110]

    def apply_snapshot(self, snapshot):
        """从跑包快照刷新状态格、列表、进度、猜测与按钮状态；密码按需取数。"""

        from modules.crack_services.models import CrackProgress
        table_targets = tuple(replace(target, progress=CrackProgress(), elapsed_seconds=0) for target in snapshot.targets)
        if table_targets != self._rendered_targets:
            self._secrets = {
                target.hash_file: self.service.password_for_display(target)
                for target in snapshot.targets
            }
        busy = self.service.is_busy
        if table_targets != self._rendered_targets or busy != self._rendered_busy:
            self.targets.set_targets(table_targets, self._secrets, busy)
            self._rendered_targets = table_targets
            self._rendered_busy = busy
        active = snapshot.targets[snapshot.current_index].hash_file if 0 <= snapshot.current_index < len(snapshot.targets) else ""
        if active and (busy or active != self._active_hash):
            self._active_hash = active
            self._display_hash = active
        display = next((target for target in snapshot.targets if target.hash_file == self._display_hash), None)
        if display is None and snapshot.targets and not busy:
            display = snapshot.targets[-1]
            self._display_hash = display.hash_file
        shown = replace(snapshot, progress=display.progress, last_cracked_file=display.hash_file) if display else snapshot
        if busy:
            shown = replace(shown, progress=snapshot.progress)
        name = mask_text(display.ssid or "（未知信号）", self.targets.mask_state()["mask_ssid_column"]) if display else "—"
        self._status_values["target"].setText(name)
        self._status_values["target"].setToolTip(name)
        bar_progress = shown.progress
        if bar_progress.total > 2147483647:
            bar_progress = replace(bar_progress, current=bar_progress.current * 10000 // bar_progress.total, total=10000)
        self.progress.apply_progress(bar_progress, "running" if shown.progress.title else "idle")
        self.percent_label.setText(f"{min(100, max(0, shown.progress.current * 100 / shown.progress.total)):.2f}%"
                                  if shown.progress.total > 0 else "—")
        guess = (shown.progress.guess or "").strip()
        self.guess_label.setText(f"正在尝试：{guess or '—'}")
        for key, label in self._device_values.items():
            value = getattr(shown.progress, key) or "—"
            label.setText(value)
            label.setToolTip(value)
        self._refresh_status(shown, self._secrets)
        self.tools.set_state(
            snapshot.task_state,
            paused=snapshot.task_state == "paused",
            has_targets=bool(snapshot.targets),
            has_result=snapshot.found_count > 0
            or any(item.status == "cracked" for item in snapshot.targets),
        )

    def _select_target(self, row, _column, _old_row, _old_column):
        """空闲时查看历史；任务期间进度区始终跟随当前执行目标。"""
        if self.service.is_busy:
            return
        targets = self.service.snapshot.targets
        if 0 <= row < len(targets):
            self._display_hash = targets[row].hash_file
            self.apply_snapshot(self.service.snapshot)

    def _refresh_privacy(self):
        """隐私开关及配置回放后立即刷新当前目标文本和提示。"""
        self.apply_snapshot(self.service.snapshot)

    def showEvent(self, event):
        """重新显示时重读结果，进度事件只更新任务字段。"""
        super().showEvent(event)
        self._rendered_targets = None
        self.apply_snapshot(self.service.snapshot)

    def _refresh_status(self, snapshot, secrets):
        """刷新状态格；平均速度按当前任务累计，本任务内不清零。"""

        progress = snapshot.progress
        total = max(0, int(progress.job_total or 0))
        index = max(0, int(progress.job_index or 0))
        values = self._status_values
        values["total"].setText(str(total) if total else "—")
        values["remain"].setText(str(max(0, total - index)) if total else "—")
        values["eta"].setText(progress.eta or "—")
        values["speed"].setText(progress.speed or "—")
        values["avg"].setText(format_speed(progress.average_speed, progress.speed_unit) if progress.average_speed > 0 else "—")
        last_password = ""
        if snapshot.last_cracked_file:
            last_password = secrets.get(snapshot.last_cracked_file, "")
        values["last"].setText(last_password if last_password else "—")
        self._tick_elapsed()

    def _tick_elapsed(self):
        """运行中刷新已用时间，终局和历史选择保持该目标的最后数值。"""

        snapshot = self.service.snapshot
        target = next((item for item in snapshot.targets if item.hash_file == self._display_hash), None)
        if target and (target.progress.title or target.elapsed_seconds):
            seconds = target.elapsed_seconds
            if target.status == "running" and snapshot.task_state == "running" and snapshot.started_at:
                seconds = max(seconds, self.service.target_elapsed())
            self._status_values["elapsed"].setText(_format_duration(seconds))
        else:
            self._status_values["elapsed"].setText("—")


__all__ = ["CrackWorkPage"]
