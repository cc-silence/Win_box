"""跑包工作页：状态格、目标列表、进度、猜测行、信息窗与右侧工具栏。"""

import time
from dataclasses import replace

from PySide6.QtCore import QEvent, Qt, Signal, QTimer
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QSplitter, QStylePainter, QVBoxLayout, QWidget

from modules.main_pages.packet_capture.openwrt.task_progress import CaptureTaskProgress
from modules.display_privacy import PrivacyLabel as QLabel
from .crack_target_table import CrackTargetTable
from .crack_tool_panel import CrackToolPanel
from modules.capture_services.privacy_mask import mask_text
from modules.crack_services.progress_metrics import password_speed, parse_speed, format_duration_hms, format_eta_hms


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
    """复用完整时分秒显示，不省略超过一小时后的秒数。"""
    return format_duration_hms(seconds)


class _ElidedLabel(QLabel):
    """仅在绘制时省略超长状态值，原文及隐私掩码仍由页面维护。"""

    def paintEvent(self, event):
        painter = QStylePainter(self)
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.contentsRect().width())
        painter.drawItemText(self.contentsRect(), self.alignment(), self.palette(),
                             self.isEnabled(), text, QPalette.WindowText)


class CrackWorkPage(QWidget):
    """跑包工作区：目标表、下方状态格与进度，底部信息窗口。

    页面只发 actionRequested（import/start/pause/resume/stop/clear/
    open_output_dir）与目标管理信号；启停逻辑由 PacketCapturePage 转交
    CrackService，不直接持有进程。
    """

    actionRequested = Signal(str)
    deleteTargets = Signal(object)
    retryTargets = Signal(object)
    clearFinished = Signal(str)
    exportTargets = Signal(object)
    splitterChanged = Signal()

    def __init__(self, service, info_panel=None, parent=None):
        super().__init__(parent)
        self.service = service
        self.setObjectName("crackWorkPage")
        self._rendered_targets = None
        self._source_targets = None
        self._rendered_busy = None
        self._rendered_batch_ids = frozenset()
        self._rendered_groups = None
        self._rendered_root_order = None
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
        self._splitter_drag_sizes = None
        left_splitter.splitterMoved.connect(self._splitter_moved)
        upper_panel = QWidget(left_splitter)
        upper_panel.setObjectName("crackCaptureUpperPanel")
        upper_layout = QVBoxLayout(upper_panel)
        upper_layout.setContentsMargins(0, 0, 0, 0)
        upper_layout.setSpacing(4)
        self.status_grid, self._status_values = self._build_status_grid(upper_panel)
        self.targets = CrackTargetTable(upper_panel, commit_checks=lambda changes:
            service._commit_structure(targets=tuple(
                replace(target, selected=changes.get(target.target_id, target.selected))
                for target in service.snapshot.targets)))
        self.progress = CaptureTaskProgress(upper_panel, show_title=False)
        self.percent_label = QLabel("—", self.progress)
        self.percent_label.setObjectName("captureDescription")
        self.percent_label.setFixedWidth(self.percent_label.fontMetrics().horizontalAdvance("100.00%") + 12)
        self.progress.layout().addWidget(self.percent_label)
        self.guess_label = _ElidedLabel("", self.status_grid)
        self.guess_label.setObjectName("captureDescription")
        self.guess_label.setTextFormat(Qt.PlainText)
        self.guess_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        progress_row = QWidget(self.status_grid)
        progress_layout = QHBoxLayout(progress_row)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        progress_layout.addWidget(self.progress, 1)
        self.status_grid.layout().addWidget(progress_row, 2, 0, 1, 6)
        self.status_grid.layout().addWidget(self._field_label("正在尝试", self.status_grid), 2, 6)
        self.status_grid.layout().addWidget(self.guess_label, 2, 7)
        self.device_grid = QWidget(upper_panel)
        device_layout = QGridLayout(self.device_grid)
        device_layout.setContentsMargins(0, 0, 0, 0)
        device_layout.setHorizontalSpacing(6)
        device_layout.setColumnStretch(12, 1)
        self._device_values = {}
        self._device_fields = {}
        for index, (key, title) in enumerate((("hw", "设备"), ("temperature", "温度"),
                ("utilization", "利用率"), ("core_clock", "核心频率"),
                ("memory_capacity", "显存"), ("workers", "线程"))):
            field = self._field_label(title, self.device_grid)
            field.setToolTip({
                "hw": "当前正在运算的 CPU 或显卡，可在跑包设置中选择。",
                "temperature": "当前设备温度。持续过热时请停止任务、检查散热，或降低运算档位。",
                "utilization": "设备正在使用的运算能力比例，接近 100% 表示比较忙，不代表任务快完成了。",
                "core_clock": "设备当前的运行频率，会随负载和温度变化；这里仅供查看，无需设置。",
                "memory_capacity": "显卡自带的内存容量，不是电脑内存，也不是字典工具的内存预算。",
                "workers": "同时工作的计算线程数。CPU 模式可通过核心数设置调整。",
            }.get(key, title))
            device_layout.addWidget(field, 0, index * 2)
            label = _ElidedLabel("—", self.device_grid)
            label.setObjectName("captureDescription")
            label.setTextFormat(Qt.PlainText)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            device_layout.addWidget(label, 0, index * 2 + 1)
            stretch = 5 if key == "hw" else 0
            device_layout.setColumnStretch(index * 2 + 1, stretch)
            self._device_values[key] = label
            self._device_fields[key] = field
        self.hw_label = self._device_values["hw"]
        # 中间不再留弹性空白：表格吃掉全部剩余高度，进度钉在表格区最下方。
        upper_layout.addWidget(self.targets, 1)
        upper_layout.addWidget(self.status_grid)
        upper_layout.addWidget(self.device_grid)
        self.rest_bar = QWidget(upper_panel)
        rest_layout = QHBoxLayout(self.rest_bar)
        rest_layout.setContentsMargins(0, 0, 0, 0)
        self.rest_label = QLabel(self.rest_bar)
        self.rest_label.setObjectName("captureDescription")
        self.rest_label.setWordWrap(True)
        from modules.main_pages.page_action_buttons import create_page_text_button
        self.rest_hold_button = create_page_text_button(self.rest_bar, "保持暂停",
            "改为手动暂停，取消本次自动继续；需要时点击右侧“继续”。")
        self.rest_hold_button.clicked.connect(lambda: self.service.set_paused(True))
        rest_layout.addWidget(self.rest_label, 1)
        rest_layout.addWidget(self.rest_hold_button)
        upper_layout.addWidget(self.rest_bar)
        left_splitter.addWidget(upper_panel)
        if info_panel is not None:
            left_splitter.addWidget(info_panel)
            left_splitter.setStretchFactor(0, 4)
            left_splitter.setStretchFactor(1, 1)
            left_splitter.setSizes([500, 110])
            left_splitter.handle(1).installEventFilter(self)
        root.addWidget(left_splitter, 3)
        self.tools = CrackToolPanel(parent=self)
        from modules.common_widgets.action_scroll_area import ActionScrollArea
        self.tools_scroll = ActionScrollArea(self.tools, self)
        root.addWidget(self.tools_scroll)
        self.tools.actionRequested.connect(self.actionRequested)
        self.targets.deleteRequested.connect(self.deleteTargets)
        self.targets.retryRequested.connect(self.retryTargets)
        self.targets.clearFinishedRequested.connect(self.clearFinished)
        self.targets.exportRequested.connect(self.exportTargets)
        self.targets.checkedChanged.connect(service.set_target_selected)
        self.targets.dropRejected.connect(lambda message: service.messageGenerated.emit(message, "warning"))
        self.targets.currentItemChanged.connect(self._select_target)
        self.targets.groupChecked.connect(service.set_group_selected)
        self.targets.passwordStatusSelected.connect(service.select_password_status)
        self.targets.groupExpanded.connect(self._set_group_expanded)
        self.targets.groupsMoved.connect(service.move_groups)
        self.targets.targetsMoved.connect(service.move_targets)
        self.targets.sortRequested.connect(service.sort_targets)
        self.targets.privacyDisplayChanged.connect(self._refresh_privacy)
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._tick_elapsed)
        self._last_table_refresh = 0.0
        service.snapshotChanged.connect(self.apply_snapshot)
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
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)
        values = {}
        cells = [
            ("当前信号", "target"), ("全部字典", "total"), ("剩余字典", "remain"), ("已用时间", "elapsed"),
            ("字典", "dictionary"), ("剩余时间", "eta"), ("当前速度", "speed"), ("平均速度", "avg"),
        ]
        for index, (name, key) in enumerate(cells):
            row, column = divmod(index, 4)
            field = self._field_label(name, box)
            field.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            if key == "elapsed":
                field.setToolTip("本次点击开始跑包后的队列总运行时间，包含准备及切换；不计手动暂停和定时休息。切换信号、字典及预设不归零。")
            if key == "eta":
                field.setToolTip("当前信号还要计算多久，不是全部信号的总时间。按当前速度估算，可能变化；读取字典等准备时间不计入。")
            grid.addWidget(field, row, column * 2)
            value = _ElidedLabel("—", box)
            value.setObjectName("captureDescription")
            value.setTextFormat(Qt.PlainText)
            value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            value.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            grid.addWidget(value, row, column * 2 + 1)
            values[key] = value
        for column in range(4):
            grid.setColumnMinimumWidth(column * 2, box.fontMetrics().horizontalAdvance("当前信号"))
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

    def _splitter_moved(self, *_args):
        """鼠标拖动期间只调整几何，释放后保存一次；其他调整仍立即通知。"""
        if self._splitter_drag_sizes is None:
            self.splitterChanged.emit()

    def _set_group_expanded(self, identity, expanded):
        """展开保存被拒绝时回放原状态，避免视图停留在未保存的展开状态。"""
        if not self.service.set_group_expanded(identity, expanded):
            snapshot = self.service.snapshot
            self.targets.set_targets(self._rendered_targets, self._secrets, self.service.is_busy,
                                     snapshot.groups, snapshot.root_order)

    def eventFilter(self, watched, event):
        if watched is self.left_splitter.handle(1):
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._splitter_drag_sizes = self.splitter_sizes()
            elif event.type() in (QEvent.MouseButtonRelease, QEvent.UngrabMouse, QEvent.Hide):
                previous = self._splitter_drag_sizes
                self._splitter_drag_sizes = None
                if previous is not None and previous != self.splitter_sizes():
                    self.splitterChanged.emit()
        return super().eventFilter(watched, event)

    def apply_snapshot(self, snapshot):
        """从跑包快照刷新状态格、列表、进度、猜测与按钮状态；密码按需取数。"""

        from modules.crack_services.models import CrackProgress
        self.rest_label.setText(snapshot.rest_status)
        self.rest_bar.setVisible(bool(snapshot.rest_status))
        self.rest_hold_button.setVisible(snapshot.rest_can_hold)
        if snapshot.targets is self._source_targets and self._rendered_targets is not None:
            table_targets = self._rendered_targets
        else:
            table_targets = tuple(replace(target, progress=CrackProgress(
                title=target.progress.title if target.status == "waiting" else ""), elapsed_seconds=0)
                for target in snapshot.targets)
        if table_targets != self._rendered_targets:
            previous = {t.hash_file: (t.status, t.result_file) for t in (self._rendered_targets or ())}
            self._secrets = {
                target.hash_file: (self._secrets.get(target.hash_file, "")
                                  if previous.get(target.hash_file) == (target.status, target.result_file)
                                  else self.service.password_for_display(target))
                for target in snapshot.targets
            }
        busy = self.service.is_busy
        batch_ids = frozenset(snapshot.batch_target_ids) if busy else frozenset()
        self.targets._maintenance_only = self.service.target_cleanup_only
        table_dirty = (table_targets != self._rendered_targets or busy != self._rendered_busy or snapshot.groups != self._rendered_groups
                or snapshot.root_order != self._rendered_root_order or batch_ids != self._rendered_batch_ids)
        if table_dirty and busy and busy == self._rendered_busy:
            # 忙时突发完成节流：250ms内表格最多刷一次；进度条、状态格不受影响。
            # 忙闲翻转（开始/结束）与分组变化不受节流，终局必刷一次。
            now = time.monotonic()
            if now - self._last_table_refresh < 0.25:
                table_dirty = False
            else:
                self._last_table_refresh = now
        if table_dirty:
            self.targets.set_targets(table_targets, self._secrets, busy, snapshot.groups, snapshot.root_order,
                                     batch_target_ids=batch_ids)
            # 只有真正重绘后才推进来源缓存：被节流时保留旧缓存，
            # 下一次快照仍按真实状态重建，终局不会停在“跑包中”。
            self._source_targets = snapshot.targets
            self._rendered_targets = table_targets
            self._rendered_busy = busy
            self._rendered_batch_ids = batch_ids
            self._rendered_groups = snapshot.groups
            self._rendered_root_order = snapshot.root_order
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
        name = mask_text(display.ssid or "（未知信号）", self.targets.display_mask_state()["mask_ssid_column"]) if display else "—"
        if busy and snapshot.batch_target_ids:
            name = f"GPU 批量：{len(snapshot.batch_target_ids)} 个信号"
        self._status_values["target"].setText(name)
        self._status_values["target"].setToolTip(name)
        bar_progress = shown.progress
        if bar_progress.total > 2147483647:
            bar_progress = replace(bar_progress, current=bar_progress.current * 10000 // bar_progress.total, total=10000)
        self.progress.apply_progress(bar_progress, "running" if shown.progress.title else "idle")
        self.percent_label.setText(f"{min(100, max(0, shown.progress.current * 100 / shown.progress.total)):.2f}%"
                                  if shown.progress.total > 0 else "—")
        guess = shown.progress.guess or ""
        self.guess_label.setText(guess or "—")
        self.guess_label.setToolTip(guess or "—")
        for key, label in self._device_values.items():
            label.ensurePolished()
            if key == "hw":
                label.setMinimumWidth(0)
                label.setMaximumWidth(280)
            else:
                label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                sample = {"temperature": "100.0°C", "utilization": "100.0%",
                          "core_clock": "9999 MHz", "memory_capacity": "999.9 GB", "workers": "1024"}[key]
                label.setFixedWidth(label.fontMetrics().horizontalAdvance(sample) + 4)
            cpu = shown.progress.speed_unit == "candidates/s" or bool(shown.progress.workers)
            visible = key in {"hw", "workers"} if cpu else key != "workers"
            label.setVisible(visible)
            self._device_fields[key].setVisible(visible)
            self.device_grid.layout().setColumnStretch(list(self._device_values).index(key) * 2 + 1,
                (5 if key == "hw" else 0) if visible else 0)
            value = getattr(shown.progress, key) or "—"
            label.setText(value)
            label.setToolTip(value)
        self._refresh_status(shown)
        self.tools.set_state(
            snapshot.task_state,
            paused=snapshot.task_state == "paused",
            has_targets=bool(snapshot.targets),
            has_result=snapshot.found_count > 0
            or any(item.status == "cracked" for item in snapshot.targets),
        )

    def _select_target(self, item, _previous):
        """空闲时查看历史；任务期间进度区始终跟随当前执行目标。"""
        if self.service.is_busy:
            return
        target = next((t for t in self.service.snapshot.targets if item and t.target_id == item.data(0, Qt.UserRole)), None)
        if target:
            self._display_hash = target.hash_file
            self.apply_snapshot(self.service.snapshot)

    def _refresh_privacy(self):
        """隐私开关及配置回放后立即刷新当前目标文本和提示。"""
        self.apply_snapshot(self.service.snapshot)

    def showEvent(self, event):
        """重新显示时重读结果，进度事件只更新任务字段。"""
        super().showEvent(event)
        self._tick_elapsed()
        self._rendered_targets = None
        self.apply_snapshot(self.service.snapshot)

    def _refresh_status(self, snapshot):
        """刷新状态格；平均速度按当前任务累计，本任务内不清零。"""

        progress = snapshot.progress
        total = max(0, int(progress.job_total or 0))
        index = max(0, int(progress.job_index or 0))
        values = self._status_values
        values["total"].setText(str(total) if total else "—")
        values["remain"].setText(str(max(0, total - index)) if total else "—")
        values["eta"].setText(format_eta_hms(progress.eta) or "—")
        values["eta"].setToolTip(progress.detail)
        speed = parse_speed(progress.speed)
        values["speed"].setText(password_speed(speed[0]) if speed else "—")
        values["speed"].setToolTip(values["speed"].text())
        values["avg"].setText(password_speed(progress.average_speed) if progress.average_speed > 0 else "—")
        values["avg"].setToolTip(values["avg"].text())
        title = progress.title or "—"
        # 只剥离执行器已知的字典前缀，准备阶段、掩码等上下文原样保留。
        for prefix in ("CPU 字典：", "GPU 字典：", "字典："):
            if title.startswith(prefix):
                title = title[len(prefix):]
                break
        values["dictionary"].setText(title)
        values["dictionary"].setToolTip(title)
        self._tick_elapsed()

    def _tick_elapsed(self):
        """仅刷新本次队列总用时；隐藏、暂停或结束后不再产生时钟刷新。"""
        elapsed = getattr(self.service, "queue_elapsed", lambda: None)()
        text = _format_duration(elapsed) if elapsed is not None else "—"
        self._status_values["elapsed"].setText(text)
        self._status_values["elapsed"].setToolTip(text)
        running = self.isVisible() and bool(getattr(self.service, "queue_elapsed_running", False))
        if running and not self._elapsed_timer.isActive():
            self._elapsed_timer.start()
        elif not running:
            self._elapsed_timer.stop()

    def hideEvent(self, event):
        self._elapsed_timer.stop()
        super().hideEvent(event)



__all__ = ["CrackWorkPage"]
