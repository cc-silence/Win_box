"""字典去重视图：复用跑包卡片和列表，只向常驻服务提交偏好及动作。"""

from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QListWidgetItem, QProgressBar,
                               QSizePolicy, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from modules.common_widgets.bounce_scroll_area import BounceScrollArea
from modules.common_widgets.combo_box import CommonComboBox as QComboBox
from modules.common_widgets.common_dialogs import MessageDialog
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.main_pages.page_action_buttons import create_page_icon_button, create_page_text_button
from ..ui_helpers import create_capture_card, create_form_row, create_path_row, set_row_visible
from .crack_settings_page import add_source_file_list


class WordlistToolsPage(QWidget):
    """展示合并、自动去重、拆分和比对；任务及偏好由服务长期拥有。"""

    def __init__(self, owner, parent=None, info_panel=None):
        super().__init__(parent)
        self.owner = owner
        self.service = owner.wordlist_tools
        self.setObjectName("wordlistToolsPage")
        self._disposed = False
        self._height_window = None
        self._expanded_height = False
        frame = QHBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        self.splitter = QSplitter(Qt.Horizontal, self)
        self.splitter.setHandleWidth(5)
        self.splitter.setChildrenCollapsible(False)
        frame.addWidget(self.splitter)
        left = QWidget(self.splitter)
        left.setMinimumWidth(0)
        outer = QVBoxLayout(left)
        outer.setContentsMargins(0, 0, 0, 0)
        if info_panel is None:
            from modules.main_pages.info_panel import InfoPanel
            info_panel = InfoPanel(self, floating_zoom_controls=True, color_success_messages=True)
        self.info_panel = info_panel
        self.info_panel.setMinimumWidth(275)
        self.info_panel.setMaximumWidth(16777215)
        self.splitter.addWidget(left)
        right = QWidget(self.splitter)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(info_panel, 1)
        self.splitter.addWidget(right)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes(self.service.preferences["splitter_sizes"])
        self._last_message = 0
        self.scroll_area = BounceScrollArea(self)
        self.scroll_area.setObjectName("captureScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(BounceScrollArea.NoFrame)
        self.content = QWidget(self.scroll_area)
        root = QVBoxLayout(self.content)
        self._content_layout = root
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        self.scroll_area.setWidget(self.content)
        outer.addWidget(self.scroll_area)

        card, layout = create_capture_card(self.content, "")
        card.findChild(QLabel, "captureGroupTitle").hide()
        margins = card.layout().contentsMargins()
        card.layout().setContentsMargins(margins.left(), margins.top(), margins.right(), margins.bottom() - 5)
        self.operation = QComboBox(card)
        self.operation.setObjectName("captureComboBox")
        for label, key in (("多文件自动去重", "auto"), ("合并去重", "merge"), ("字典对比", "compare"),
                           ("字典合并", "concatenate"), ("字典拆分", "split")):
            self.operation.addItem(label, key)
        layout.addLayout(create_form_row(card, "处理方式", self.operation,
            "选择后查看下方说明。所有方式均将结果另存到输出目录，原文件不变。"))
        self.rules = QLabel(card)
        self.rules.setObjectName("captureProgressTitle")
        self.rules.setWordWrap(True)
        self.rules.setToolTip("每行填写一个密码。处理结果另存，原字典不变；去重后密码顺序可能改变。若提示文字编码不支持，请先将字典另存为 UTF-8 文本再试。")
        layout.addWidget(self.rules)
        self.rules_detail = QLabel(card)
        self.rules_detail.setObjectName("captureDescription")
        self.rules_detail.setWordWrap(True)
        layout.addWidget(self.rules_detail)
        filter_layout = QHBoxLayout()
        layout.addLayout(filter_layout)
        root.addWidget(card)
        pair = QHBoxLayout()
        pair.setSpacing(8)
        root.addLayout(pair)
        self.input_card, self.inputs = self._build_list(pair, "待处理字典", "参与处理的文本字典，可多选添加或拖入文件。", "inputs")
        pair.setStretch(0, 1)
        self.input_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        options = QWidget(self.content)
        options_layout = QVBoxLayout(options)
        options_layout.setContentsMargins(0, 0, 0, 0)
        options_layout.setSpacing(8)
        pair.addWidget(options, 1)
        self.target_card, target_layout = create_capture_card(self.content, "目标字典", "选择要过滤的文件，结果另存，原文件不变。")
        self.target_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.target = QLineEdit(self.target_card)
        self.target.setObjectName("captureLineEdit")
        self.target_button = create_page_icon_button(self, ":/icons/images/icons/cil-folder-open.png", "选择一个要过滤并另存结果的目标字典。")
        target_layout.addLayout(create_path_row(self.target_card, "目标文件", self.target, self.target_button,
            "只选一个文件。结果另存到输出目录，参考字典和目标字典均不修改。"))
        options_layout.addWidget(self.target_card, 0, Qt.AlignTop)

        self.options_card, layout = create_capture_card(self.content, "输出与资源", "临时文件放在输出目录下；大字典需要足够的磁盘空间。")
        self.performance = QComboBox(self.options_card)
        self.performance.setObjectName("captureComboBox")
        for label, key in (("节能", "low"), ("标准", "balanced"), ("高性能", "high")):
            self.performance.addItem(label, key)
        layout.addLayout(create_form_row(self.options_card, "性能档位", self.performance,
            "平时选“标准”；处理时还要使用电脑，可选“节能”；电脑空闲、想优先处理字典，可选“高性能”。电脑同时运行其他软件时，档位差别更明显。"))
        self.memory_mb = QSpinBox(self.options_card)
        self.memory_mb.setObjectName("captureSpinBox")
        self.memory_mb.setRange(128, 8192)
        self.memory_mb.setSuffix(" MiB")
        layout.addLayout(create_form_row(self.options_card, "内存预算", self.memory_mb,
            "不知道怎么选就保留 512。处理大字典且空闲内存充足时，可调到 1024、2048 或更高，通常能减少磁盘读写、加快去重；小字典不一定更快。1024 MiB 约为 1 GB。请给系统和其他软件留出内存，不要把剩余内存全部填进去；程序总占用还会略高于此值。"))
        self.filter_length = QCheckBox("位数限制", card)
        self.filter_length.setToolTip("需要排除过短或过长的密码时勾选。默认保留 8～32 位，8 位和 32 位也保留，空格算一位。只在两种去重方式下生效，不勾选就不限制长度。")
        filter_layout.addWidget(self.filter_length)
        self.min_length, self.max_length = QSpinBox(card), QSpinBox(card)
        for text, spin in (("小于", self.min_length), ("大于", self.max_length)):
            label = QLabel(text, card)
            label.setObjectName("captureFormLabel")
            filter_layout.addWidget(label)
            spin.setObjectName("captureSpinBox")
            spin.setRange(0, 1048576)
            spin.setMaximumWidth(90)
            spin.setToolTip("填写要保留的最短和最长位数，默认 8 和 32；超出范围的密码不写入结果。勾选“位数限制”后才生效。")
            filter_layout.addWidget(spin)
        self.filter_chinese = QCheckBox("去掉包含中文字符的密码", card)
        self.filter_chinese.setToolTip("确定密码不会含汉字时再勾选，含汉字的整行密码将不写入结果。不勾选则保留。只在两种去重方式下生效，原字典不变。")
        filter_layout.addWidget(self.filter_chinese)
        filter_layout.addStretch(1)
        self.split_mode = QComboBox(self.options_card)
        self.split_mode.setObjectName("captureComboBox")
        self.split_mode.addItem("按份数均分行数", "parts")
        self.split_mode.addItem("按大小（MiB）", "size")
        self.split_parts = QSpinBox(self.options_card)
        self.split_parts.setObjectName("captureSpinBox")
        self.split_parts.setRange(2, 10000)
        self.split_parts.setSuffix(" 份")
        self.split_size_mb = QSpinBox(self.options_card)
        self.split_size_mb.setObjectName("captureSpinBox")
        self.split_size_mb.setRange(1, 1048576)
        self.split_size_mb.setSuffix(" MiB")
        self.split_rows = [
            create_form_row(self.options_card, "拆分模式", self.split_mode, "想分成指定数量的文件，选“按份数”；想控制每个文件的大小，选“按大小”。每份原字典分别拆分。"),
            create_form_row(self.options_card, "每文件份数", self.split_parts, "默认 2 份；行数不足时减少非空分片，不生成空文件。"),
            create_form_row(self.options_card, "每片大小", self.split_size_mb, "每个小文件的大致大小，默认 100，约为 100 MB。需要更小的文件就调低；为保持每条密码完整，个别文件可能超出这个大小。"),
        ]
        for row in self.split_rows:
            layout.addLayout(row)
        self.output_dir = QLineEdit(self.options_card)
        self.output_dir.setObjectName("captureLineEdit")
        self.output_button = create_page_icon_button(self, ":/icons/images/icons/cil-folder-open.png", "选择字典结果的基础目录。")
        self.output_row = create_path_row(self.options_card, "输出目录", self.output_dir, self.output_button,
            "每次在此目录下创建唯一结果子目录；临时文件也放在此处，结束后清理。")
        layout.addLayout(self.output_row)
        layout.addStretch(1)
        options_layout.addWidget(self.options_card, 1)
        root.addStretch(1)

        # 进度跟随右侧信息窗口；操作按钮仍固定在左侧滚动表单外。
        self.status = QLabel(right)
        self.status.setObjectName("captureDescription")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        right_layout.addWidget(self.status)
        self.progress = QProgressBar(right)
        self.progress.setObjectName("captureProgressBar")
        right_layout.addWidget(self.progress)
        row = QHBoxLayout()
        self.start_button = create_page_text_button(self, "开始处理", "按当前设置处理字典。有暂停任务时从最近保存的位置继续；请保持原字典和输出目录不变。")
        self.pause_button = create_page_text_button(self, "暂停", "仅两种去重方式支持。保留进度并释放计算资源，稍后或重启软件后可以继续；暂停数据会占用输出目录空间。每次连续运行最多 24 小时，到时保留去重进度，可继续。")
        self.stop_button = create_page_text_button(self, "停止处理", "放弃本次任务并清理暂停数据，再开始将从头处理；原字典和以前的结果保留。想稍后继续请点暂停。")
        self.open_button = create_page_text_button(self, "打开结果目录", "打开最近一次任务实际生成的结果子目录。")
        for button in (self.start_button, self.pause_button, self.stop_button, self.open_button):
            row.addWidget(button)
        outer.addLayout(row)
        self._load_preferences()
        self.input_panel.heightChanged.connect(self._save_input_height)
        for widget in (self.operation, self.split_mode, self.performance):
            widget.currentIndexChanged.connect(self._save_preferences)
        self.min_length.valueChanged.connect(self.max_length.setMinimum)
        self.max_length.valueChanged.connect(self.min_length.setMaximum)
        for widget in (self.filter_length, self.filter_chinese):
            widget.toggled.connect(self._save_preferences)
        for widget in (self.memory_mb, self.split_parts, self.split_size_mb, self.min_length, self.max_length):
            widget.valueChanged.connect(self._save_preferences)
        self.output_dir.editingFinished.connect(self._save_preferences)
        self.target.editingFinished.connect(self._save_preferences)
        self.target_button.clicked.connect(self._choose_target)
        self.splitter.splitterMoved.connect(self._save_layout)
        self.output_button.clicked.connect(self._choose_output)
        self.start_button.clicked.connect(self._start)
        self.stop_button.clicked.connect(self.service.stop_async)
        self.pause_button.clicked.connect(self.service.pause_async)
        self.open_button.clicked.connect(self._open_result)
        self.service.snapshotChanged.connect(self.apply_snapshot)
        self.service.messageGenerated.connect(self._append_message)
        for entry in self.service.messages:
            self._append_message(*entry)
        self.apply_snapshot(self.service.snapshot)

    def showEvent(self, event):
        """监听实际顶层窗口状态，切换标签后也能同步全屏布局。"""
        super().showEvent(event)
        window = self.window()
        if window is not self._height_window:
            if self._height_window is not None:
                self._height_window.removeEventFilter(self)
            self._height_window = window
            window.installEventFilter(self)
        self._sync_window_height()

    def eventFilter(self, watched, event):
        if watched is self._height_window and event.type() == QEvent.WindowStateChange:
            self._sync_window_height()
        return super().eventFilter(watched, event)

    def _sync_window_height(self):
        """最大化/全屏填充可用高度；普通窗口恢复显式偏好，不写配置。"""
        window = self.window()
        self._expanded_height = window.isMaximized() or window.isFullScreen()
        self.input_panel.set_panel_height(None if self._expanded_height else self._normal_input_height)
        self.input_card.layout().setAlignment(Qt.Alignment() if self._expanded_height else Qt.AlignTop)
        self.input_panel.handle.setEnabled(not self._expanded_height)
        self._content_layout.setStretch(1, int(self._expanded_height))
        self._content_layout.setStretch(2, int(not self._expanded_height))

    def _save_input_height(self, height):
        """只保存普通窗口的手动高度，全屏伸展不覆盖用户偏好。"""
        if not self._expanded_height:
            self._normal_input_height = height
            self._save_preferences()

    def _build_list(self, root, title, description, key):
        """装配多选列表，外部拖放复用既有字典列表组件。"""
        card, layout = create_capture_card(self.content, title, description)
        for label in card.findChildren(QLabel):
            label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        card.layout().setStretch(card.layout().count() - 1, 1)
        card.layout().setAlignment(Qt.AlignTop)
        widget, _, _ = add_source_file_list(
            card, layout, lambda paths: self._append_paths(key, paths),
            lambda: self._choose_inputs(key), lambda: self._remove_inputs(key),
            "拖入本地文本文件；Ctrl/Shift 可多选，Delete 移除选中引用，不删除磁盘文件。",
            lambda: self._clear_inputs(key), minimum_height=200)
        root.addWidget(card)
        self.input_panel = widget.parentWidget()
        return card, widget

    def _load_preferences(self):
        data = self.service.preferences
        self._normal_input_height = data["input_table_height"]
        self.input_panel.set_panel_height(self._normal_input_height)
        for key in ("operation", "split_mode", "performance"):
            widget = getattr(self, key)
            widget.setCurrentIndex(widget.findData(data[key]))
        for key in ("memory_mb", "split_parts", "split_size_mb", "min_length", "max_length"):
            getattr(self, key).setValue(data[key])
        self.min_length.setMaximum(data["max_length"])
        self.max_length.setMinimum(data["min_length"])
        for key in ("filter_length", "filter_chinese"):
            getattr(self, key).setChecked(data[key])
        for key in ("inputs",):
            widget = getattr(self, key)
            for path in data[key]:
                shown = CaptureSettingsManager.conversion_path(path)
                item = QListWidgetItem(Path(shown).name, widget)
                item.setData(Qt.UserRole, shown)
                item.setToolTip(shown)
        self.output_dir.setText(CaptureSettingsManager.conversion_path(data["output_dir"]))
        self.target.setText(CaptureSettingsManager.conversion_path(data["target"]))
        self._update_mode()

    def collect_preferences(self):
        """收集视图输入，规范化和持久化统一交给服务。"""
        data = {key: getattr(self, key).value() for key in ("memory_mb", "split_parts", "split_size_mb", "min_length", "max_length")}
        data.update({key: getattr(self, key).isChecked() for key in ("filter_length", "filter_chinese")})
        data.update(operation=self.operation.currentData(), split_mode=self.split_mode.currentData(),
                    resume_dir=self.service.preferences.get("resume_dir", ""),
                    output_dir=self.output_dir.text().strip(), target=self.target.text().strip(),
                    performance=self.performance.currentData(), splitter_sizes=self.service.preferences["splitter_sizes"],
                     input_table_height=self._normal_input_height)
        for key in ("inputs",):
            widget = getattr(self, key)
            data[key] = [widget.item(index).data(Qt.UserRole) for index in range(widget.count())]
        return data

    def _save_preferences(self, *_):
        self._update_mode()
        try:
            self.service.set_preferences(self.collect_preferences())
        except (OSError, ValueError) as exc:
            MessageDialog("字典设置保存失败", f"{exc}\n请检查路径及配置目录权限后重试。", self.window()).exec()
            return False
        return True

    def _update_mode(self):
        mode = self.operation.currentData()
        filtering = mode in ("auto", "merge")
        self.filter_length.setEnabled(filtering)
        self.filter_chinese.setEnabled(filtering)
        self.min_length.setEnabled(filtering and self.filter_length.isChecked())
        self.max_length.setEnabled(filtering and self.filter_length.isChecked())
        instructions = {
            "concatenate": ("按列表顺序把多个字典合成一份，保留重复密码。", "结果另存为新文件，原文件不变。"),
            "merge": ("将多个字典合成一份，每个密码只保留一次。", "结果另存为新文件，原文件不变。"),
            "auto": ("分别去重多个字典，重复密码优先保留在较大的字典中。", "每份字典都会另存结果，原文件不变；去重后可能为空。"),
            "split": ("把每个字典拆成多个小文件。", "可按份数或每份大小拆分，原文件不变。"),
            "compare": ("过滤掉目标字典中参考字典里已有的密码，另存剩余内容。", "结果另存到输出目录，参考字典和目标字典均不修改。"),
        }
        self.rules.setText(instructions[mode][0])
        self.rules_detail.setText(instructions[mode][1])
        compare = mode == "compare"
        self.target_card.setVisible(compare)
        self.input_card.findChild(QLabel, "captureGroupTitle").setText("参考字典（只读）" if compare else "待处理字典")
        set_row_visible(self.output_row, True)
        split = self.operation.currentData() == "split"
        size = self.split_mode.currentData() == "size"
        for row, visible in zip(self.split_rows, (split, split and not size, split and size)):
            set_row_visible(row, visible)

    def _choose_target(self):
        """单文件选择 B，取消选择保持旧值。"""
        path, _ = QFileDialog.getOpenFileName(self.window(), "选择目标字典", self.target.text(),
            "文本字典 (*.txt *.lst *.dic *.wordlist);;所有文件 (*.*)")
        if path:
            self.target.setText(path)
            self._save_preferences()

    def _save_layout(self, *_):
        """布局偏好独立于冻结任务，可在执行期间调整。"""
        data = self.service.preferences
        data["splitter_sizes"] = self.splitter.sizes()
        try:
            self.service.set_preferences(data)
        except (OSError, ValueError) as exc:
            self.service.log(f"保存字典面板比例失败：{exc}", "error")

    @Slot(int, str, str)
    def _append_message(self, number, text, level):
        """按消息序号回放，不重复追加实时通知。"""
        if number > self._last_message:
            self._last_message = number
            self.info_panel.append_info(text, level)

    def _choose_inputs(self, key):
        paths, _ = QFileDialog.getOpenFileNames(self.window(), "添加文本字典", self.output_dir.text(),
            "文本字典 (*.txt *.lst *.dic *.wordlist);;所有文件 (*.*)")
        if paths:
            self._append_paths(key, paths)

    def _append_paths(self, key, paths):
        if self.service.is_busy:
            return False
        widget = getattr(self, key)
        try:
            for path in paths:
                if not Path(path).is_file():
                    raise ValueError(f"{path}：不是可用文件，请选择本地文本字典。")
        except (OSError, ValueError) as exc:
            MessageDialog("无法添加字典", str(exc), self.window()).exec()
            return False
        seen = {Path(widget.item(index).data(Qt.UserRole)) for index in range(widget.count())}
        for path in paths:
            if Path(path) in seen:
                continue
            item = QListWidgetItem(Path(path).name, widget)
            item.setData(Qt.UserRole, str(path))
            item.setToolTip(str(path))
            seen.add(Path(path))
        return self._save_preferences()

    def _remove_inputs(self, key):
        if self.service.is_busy:
            return
        widget = getattr(self, key)
        for item in widget.selectedItems():
            widget.takeItem(widget.row(item))
        self._save_preferences()

    def _clear_inputs(self, key):
        """只清空引用，运行期间拒绝修改冻结列表。"""
        if not self.service.is_busy:
            getattr(self, key).clear()
            self._save_preferences()

    def _choose_output(self):
        directory = QFileDialog.getExistingDirectory(self.window(), "选择字典结果目录", self.output_dir.text())
        if directory:
            self.output_dir.setText(directory)
            self._save_preferences()

    def _start(self):
        if not self._save_preferences():
            return
        try:
            if not self.service.start_async():
                MessageDialog("暂不能开始", "已有后台任务或程序正在退出，请等待清理完成。", self.window()).exec()
        except (OSError, ValueError) as exc:
            MessageDialog("无法处理字典", str(exc), self.window()).exec()

    @Slot(object)
    def apply_snapshot(self, snapshot):
        """按常驻快照回放进度和终局；不执行文件处理，不重复累积日志。"""
        busy = self.service.is_busy
        resumable = self.service.has_resume
        self.content.setEnabled(not busy and not resumable)
        self.start_button.setEnabled(not busy)
        self.start_button.setText("继续" if resumable and not busy else "开始处理")
        self.pause_button.setEnabled(snapshot["state"] == "running" and resumable)
        self.pause_button.setText("正在暂停" if snapshot["state"] == "pausing" else "暂停")
        self.stop_button.setEnabled(snapshot["state"] == "running" or (not busy and resumable))
        self.stop_button.setText("正在停止" if snapshot["state"] == "stopping" else "停止处理")
        total = max(0, int(snapshot["total"]))
        current = max(0, int(snapshot["current"]))
        self.progress.setVisible(self.service.is_busy)
        self.progress.setRange(0, 10000 if total else 0)
        if total:
            self.progress.setValue(min(10000, current * 10000 // total))
        text = f"{snapshot['phase']}\n{snapshot['detail']}".strip()
        result = snapshot["result"]
        if result:
            text += (f"\n读取 {result['input_lines']} 行，输出 {result['output_lines']} 行，"
                     f"移除 {result['removed_lines']} 行；{len(result['files'])} 个文件，"
                      f"耗时 {result['elapsed_seconds']:.2f} 秒。\n{result['output_dir']}")
            if "filtered_lines" in result:
                text += f"\n规则过滤 {result['filtered_lines']} 行，重复移除 {result['duplicate_lines']} 行。"
        self.status.setText(text)
        self.open_button.setEnabled(bool(result and result.get("output_dir")) and not self.service.is_busy)

    def _open_result(self):
        result = self.service.snapshot["result"]
        if not result:
            return
        directory = result["output_dir"]
        if not Path(directory).is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(directory)):
            MessageDialog("打开结果目录失败", f"目录不可用：{directory}。请检查是否已移动或删除。", self.window()).exec()

    def dispose(self):
        """断开长期服务订阅；页面消失不会停止任务。"""
        if self._disposed:
            return
        self._disposed = True
        if self._height_window is not None:
            self._height_window.removeEventFilter(self)
            self._height_window = None
        self.service.snapshotChanged.disconnect(self.apply_snapshot)
        self.service.messageGenerated.disconnect(self._append_message)
        self.stop_button.clicked.disconnect(self.service.stop_async)
        self.pause_button.clicked.disconnect(self.service.pause_async)
