"""字典去重视图：复用跑包卡片和列表，只向常驻服务提交偏好及动作。"""

from modules.common_widgets.spin_box import CommonSpinBox as QSpinBox
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, Slot
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFileDialog, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QListWidgetItem, QProgressBar, QScrollArea,
                               QSizePolicy, QSpacerItem, QSplitter, QVBoxLayout, QWidget)

from modules.common_widgets.bounce_scroll_area import BounceScrollArea
from modules.common_widgets.combo_box import CommonComboBox as QComboBox
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.progress_metrics import format_duration_hms
from modules.main_pages.page_action_buttons import create_page_icon_button, create_page_text_button
from ..ui_helpers import create_capture_card, create_form_row, create_path_row, set_row_visible
from .crack_settings_page import add_source_file_list
from .wordlist_tools_widgets import CompareDedupCheckBox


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
        self.right_splitter = QSplitter(Qt.Vertical, right)
        self.right_splitter.setHandleWidth(5)
        self.right_splitter.setChildrenCollapsible(False)
        right_layout.addWidget(self.right_splitter, 1)
        self.right_splitter.addWidget(info_panel)
        self.status_pane = QFrame(self.right_splitter)
        self.status_pane.setObjectName("captureCard")
        self.status_pane.setAttribute(Qt.WA_StyledBackground, True)
        status_layout = QVBoxLayout(self.status_pane)
        status_layout.setContentsMargins(8, 6, 8, 6)
        self.right_splitter.addWidget(self.status_pane)
        self.right_splitter.setStretchFactor(0, 1)
        self.right_splitter.setStretchFactor(1, 0)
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
        outer.addWidget(self.scroll_area, 1)

        card, layout = create_capture_card(self.content, "")
        card.findChild(QLabel, "captureGroupTitle").hide()
        self.mode_card = card
        margins = card.layout().contentsMargins()
        card.layout().setContentsMargins(margins.left(), margins.top(), margins.right(), margins.bottom() - 5)
        self.operation = QComboBox(card)
        self.operation.setObjectName("captureComboBox")
        for label, key in (("多文件自动去重", "auto"), ("合并去重", "merge"), ("多文件对比去重", "compare"),
                           ("字典过滤", "filter"),
                           ("字典合并", "concatenate"), ("字典拆分", "split")):
            self.operation.addItem(label, key)
        layout.addLayout(create_form_row(card, "处理方式", self.operation,
            "选择后查看下方说明。所有方式均将结果另存到输出目录，原文件不变。"))
        self.rules = QLabel(card)
        self.rules.setObjectName("captureProgressTitle")
        self.rules.setWordWrap(True)
        self.rules.setToolTip("每行填写一个密码。处理结果另存，原字典不变；去重后密码顺序可能改变。若提示文字编码不支持，请先将字典另存为 UTF-8 文本再试。")
        layout.addWidget(self.rules)
        filter_layout = QHBoxLayout()
        layout.addLayout(filter_layout)
        root.addWidget(card)
        pair = QHBoxLayout()
        pair.setSpacing(8)
        root.addLayout(pair)
        self.pair = pair
        self._panels = {}
        self._list_action_buttons = {}
        self.input_card, self.inputs = self._build_list(pair, "待处理字典", "参与处理的文本字典，可多选添加或拖入文件。", "inputs")
        pair.setStretch(0, 1)
        self.input_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.setStretch(1, 1)
        options = QWidget(self.content)
        self.options = options
        self.options.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        options_layout = QVBoxLayout(options)
        options_layout.setContentsMargins(0, 0, 0, 0)
        options_layout.setSpacing(8)
        self.options_layout = options_layout
        pair.addWidget(options, 1)
        self.target_card, self.targets = self._build_list(
            options_layout, "目标字典", "要过滤并另存结果的字典，可多选添加或拖入文件，原文件不变。",
            "targets", minimum_height=200)
        self.compare_inner_dedup = CompareDedupCheckBox(self.target_card)
        self.compare_inner_dedup.setToolTip("勾选后，先去掉参考字典中已有的密码，再按优先保留设置去除目标文件内及目标文件之间的重复。位数限制、汉字过滤仍按各自开关生效；参考原文件不变，结果另存。")
        self.targets.action_layout.addWidget(self.compare_inner_dedup, 0, Qt.AlignVCenter)
        self._compare_footer_space = QSpacerItem(0, 0, QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.inputs.action_layout.addItem(self._compare_footer_space)
        self.compare_inner_dedup.preferredHeightChanged.connect(self._sync_compare_footer)

        self.options_card, layout = create_capture_card(self.content, "输出与资源", "临时文件放在输出目录下；大字典需要足够的磁盘空间。")
        self.options_card_layout = layout
        self.options_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        # 内容区拉伸顶住标题与说明，卡片长高时行位置不动；按对象绑定，不怕头部行插入移位。
        self.options_card.layout().setStretchFactor(layout, 1)
        card_layout = self.options_card.layout()
        self._options_title = card_layout.itemAt(0).widget()
        self._options_desc = card_layout.itemAt(1).widget() if card_layout.count() > 2 else None
        self._options_header_row = QWidget(self.options_card)
        self._options_header_row.hide()
        header_layout = QHBoxLayout(self._options_header_row)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(12)
        header_layout.setAlignment(Qt.AlignVCenter)
        self._options_header_layout = header_layout
        self.performance = QComboBox(self.options_card)
        self.performance.setObjectName("captureComboBox")
        for label, key in (("节能", "low"), ("标准", "balanced"), ("高性能", "high")):
            self.performance.addItem(label, key)
        self.memory_mb = QSpinBox(self.options_card)
        self.memory_mb.setObjectName("captureSpinBox")
        self.memory_mb.setRange(128, 8192)
        self.memory_mb.setSuffix(" MiB")
        self.perf_row = create_form_row(self.options_card, "性能档位", self.performance,
            "平时选“标准”；处理时还要使用电脑，可选“节能”；电脑空闲、想优先处理字典，可选“高性能”。电脑同时运行其他软件时，档位差别更明显。")
        layout.addLayout(self.perf_row)
        self.mem_row = create_form_row(self.options_card, "内存预算", self.memory_mb,
            "不知道怎么选就保留 512。处理大字典且空闲内存充足时，可调到 1024、2048 或更高，通常能减少磁盘读写、加快去重；小字典不一定更快。1024 MiB 约为 1 GB。请给系统和其他软件留出内存，不要把剩余内存全部填进去；程序总占用还会略高于此值。")
        layout.addLayout(self.mem_row)
        self.filter_length = QCheckBox("位数限制", card)
        self.filter_length.setToolTip("需要排除过短或过长的密码时勾选。默认保留 8～64 位，8 位和 64 位也保留，空格算一位。")
        filter_layout.addWidget(self.filter_length)
        self.min_length, self.max_length = QSpinBox(card), QSpinBox(card)
        for text, spin in (("小于", self.min_length), ("大于", self.max_length)):
            label = QLabel(text, card)
            label.setObjectName("captureFormLabel")
            filter_layout.addWidget(label)
            spin.setObjectName("captureSpinBox")
            spin.setRange(0, 1048576)
            spin.set_compact_digits(2)
            spin.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            spin.setToolTip("填写要保留的最短和最长位数，默认 8 和 64；超出范围的密码不写入结果。勾选“位数限制”后才生效。")
            filter_layout.addWidget(spin)
        self.filter_chinese = QCheckBox("去掉包含汉字的密码", card)
        self.filter_chinese.setToolTip("确定密码不会含汉字时再勾选，含汉字的整行密码将不写入结果。不勾选则保留。")
        filter_layout.addWidget(self.filter_chinese)
        self.dedup_keep_group = QButtonGroup(card)
        self.dedup_keep_group.setExclusive(True)
        self.dedup_keep_large = QCheckBox("优先保留大文件", card)
        self.dedup_keep_small = QCheckBox("优先保留小文件", card)
        self.dedup_keep_large.setToolTip("去重时重复密码只保留一次；选大文件则保留在较大字典的结果中，选小文件则保留在较小字典中；所有去重方式均按此规则。")
        self.dedup_keep_small.setToolTip("去重时重复密码只保留一次；选小文件则保留在较小字典的结果中，选大文件则相反；所有去重方式均按此规则。")
        self.dedup_keep_group.addButton(self.dedup_keep_large)
        self.dedup_keep_group.addButton(self.dedup_keep_small)
        filter_layout.addWidget(self.dedup_keep_large)
        filter_layout.addWidget(self.dedup_keep_small)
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
        self.after_action = QComboBox(self.options_card)
        self.save_removed = QCheckBox("保存重复及过滤内容（用于核对）", self.options_card)
        self.save_removed.setToolTip("用于去重和字典过滤。开启后按来源分别保存移除内容；字典过滤只保存过滤行，不去重。对比模式只保存目标字典移除的内容，内部去重开关不影响此选项。会增加磁盘占用和写入时间；过滤行及编码异常行保留原始字节，过滤文件沿用来源编码。")
        layout.addWidget(self.save_removed)
        self.after_action.setObjectName("captureComboBox")
        for label, key in (("无操作", "none"), ("关机", "shutdown"), ("睡眠", "sleep")):
            self.after_action.addItem(label, key)
        layout.addLayout(create_form_row(self.options_card, "完成后", self.after_action,
            "正常完成后显示 30 秒倒计时，可取消；取消、失败或还有其他任务运行时不执行。"))
        self.inline_container = QWidget(self.options_card)
        inline = QHBoxLayout(self.inline_container)
        inline.setContentsMargins(0, 0, 0, 0)
        inline.setSpacing(8)
        self.inline_perf_label = QLabel("性能档位", self.inline_container)
        self.inline_perf_label.setObjectName("captureFormLabel")
        self.inline_perf_label.setMinimumWidth(56)
        self.inline_mem_label = QLabel("内存预算", self.inline_container)
        self.inline_mem_label.setObjectName("captureFormLabel")
        self.inline_mem_label.setMinimumWidth(56)
        self.inline_out_label = QLabel("输出目录", self.inline_container)
        self.inline_out_label.setObjectName("captureFormLabel")
        self.inline_out_label.setMinimumWidth(56)
        self.inline_layout = inline
        layout.addWidget(self.inline_container)
        self.inline_container.hide()
        layout.addStretch(1)
        self.storage_hint = QLabel(self.options_card)
        self.storage_hint.setObjectName("captureDescription")
        self.storage_hint.setWordWrap(True)
        layout.addWidget(self.storage_hint)
        options_layout.addWidget(self.options_card, 1)
        root.addStretch(0)

        # 进度跟随右侧信息窗口；操作按钮仍固定在左侧滚动表单外。
        # 状态区可拖拽高度（纵向分隔条）、支持鼠标复制；内容过长时纵向滚动。
        self.status_scroll = QScrollArea(self.status_pane)
        self.status_scroll.setObjectName("captureScrollArea")
        self.status_scroll.setWidgetResizable(True)
        self.status_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.status_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.status_scroll.setFrameShape(QScrollArea.NoFrame)
        self.status = QLabel(self.status_scroll)
        self.status.setObjectName("captureDescription")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.status_scroll.setWidget(self.status)
        self.status.setAutoFillBackground(False)
        self.status_scroll.viewport().setAutoFillBackground(False)
        self.status_scroll.setMinimumHeight(2 * self.status_scroll.minimumSizeHint().height() - 12)
        status_layout.addWidget(self.status_scroll, 1)
        self.progress = QProgressBar(self.status_pane)
        self.progress.setObjectName("wordlistToolsProgressBar")
        self.progress.setTextVisible(True)
        status_layout.addWidget(self.progress)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.start_button = create_page_text_button(self, "开始处理", "按当前设置处理字典。有暂停任务时从最近保存的位置继续；请保持原字典和输出目录不变。")
        self.pause_button = create_page_text_button(self, "暂停", "自动去重、合并去重和对比去重支持。每 15 分钟、文件完成及主动暂停时保存进度；死机后从最后成功保存的位置重算未提交部分。保留进度并释放计算资源，重启后可以继续；暂停数据占用输出目录空间。每次连续运行最多 24 小时，到时保留进度。")
        self.stop_button = create_page_text_button(self, "取消任务", "取消后将放弃本次任务并删除临时文件和已保存进度；原字典和以前的结果保留。想稍后继续请点暂停。")
        self.open_button = create_page_text_button(self, "打开结果目录", "处理时打开工作中目录；完成后打开实际生成的结果目录。")
        for button in (self.start_button, self.pause_button, self.stop_button, self.open_button):
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        # 底部两组与上方双列同为 1:1，分隔线与上方卡片缝隙对齐。
        left_actions = QHBoxLayout()
        left_actions.setSpacing(8)
        left_actions.addWidget(self.start_button)
        left_actions.addWidget(self.pause_button)
        right_actions = QHBoxLayout()
        right_actions.setSpacing(8)
        right_actions.addWidget(self.stop_button)
        right_actions.addWidget(self.open_button)
        row.addLayout(left_actions, 1)
        row.addLayout(right_actions, 1)
        outer.addLayout(row)
        self._compare_layout = False
        self._options_header_shown = False
        self._pre_compare_height = None
        self._syncing_height = False
        for panel in self._panels.values():
            panel.installEventFilter(self)
        self._load_preferences()
        self._panels["inputs"].heightChanged.connect(lambda height: self._save_input_height(height, "inputs"))
        self._panels["targets"].heightChanged.connect(lambda height: self._save_input_height(height, "targets"))
        for widget in (self.operation, self.split_mode, self.performance, self.after_action):
            widget.currentIndexChanged.connect(self._save_preferences)
        self.min_length.valueChanged.connect(self.max_length.setMinimum)
        self.max_length.valueChanged.connect(self.min_length.setMaximum)
        for widget in (self.filter_length, self.filter_chinese, self.compare_inner_dedup, self.dedup_keep_large, self.dedup_keep_small, self.save_removed):
            widget.toggled.connect(self._save_preferences)
        for widget in (self.memory_mb, self.split_parts, self.split_size_mb, self.min_length, self.max_length):
            widget.valueChanged.connect(self._save_preferences)
        self.output_dir.editingFinished.connect(self._save_preferences)
        self.splitter.splitterMoved.connect(self._save_layout)
        self.output_button.clicked.connect(self._choose_output)
        self.start_button.clicked.connect(self._start)
        self.stop_button.clicked.connect(self._confirm_cancel)
        self.pause_button.clicked.connect(self._pause_or_resume)
        self.open_button.clicked.connect(self._open_result)
        self.service.snapshotChanged.connect(self.apply_snapshot)
        self.service.preferencesChanged.connect(self._reload_source_lists)
        self.service.messageGenerated.connect(self._append_message)
        self.service.directoryOpened.connect(self._directory_opened)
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
        elif (event.type() == QEvent.Resize and not self._expanded_height
                and not self._syncing_height and self._compare_layout):
            # 对比模式双列表拖拽实时等高；松开后的保存仍走 heightChanged。
            for key, panel in self._panels.items():
                if watched is panel:
                    other = self._panels["targets" if key == "inputs" else "inputs"]
                    if other.panel_height != panel.panel_height:
                        self._syncing_height = True
                        try:
                            self._set_panel_height("targets" if key == "inputs" else "inputs", panel.panel_height)
                        finally:
                            self._syncing_height = False
                    break
        return super().eventFilter(watched, event)

    def _set_panel_height(self, key, height):
        """显式高度只作最小值，窗口增高时列表继续伸展；None 仍为完全填充。"""
        panel = self._panels[key]
        panel.set_panel_height(height)
        if height is None:
            return
        explicit = panel.panel_height
        panel.view.setMinimumHeight(explicit)
        panel.view.setMaximumHeight(16777215)
        panel.setMinimumHeight(explicit + panel.handle.height())
        panel.setMaximumHeight(16777215)
        panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def _sync_window_height(self):
        """最大化/全屏填充可用高度；普通窗口以显式偏好为最小高度，不写配置。"""
        window = self.window()
        self._expanded_height = window.isMaximized() or window.isFullScreen()
        height = None if self._expanded_height else self._normal_input_height
        for key, card in (("inputs", self.input_card), ("targets", self.target_card)):
            self._set_panel_height(key, height)
            card.layout().setAlignment(Qt.Alignment() if self._expanded_height else Qt.AlignTop)
            self._panels[key].handle.setEnabled(not self._expanded_height)
        self._content_layout.setStretch(1, 1)

    def _save_input_height(self, height, key):
        """只保存普通窗口的手动高度，全屏伸展不覆盖用户偏好；双列表同高联动。"""
        if self._expanded_height or self._syncing_height:
            return
        self._syncing_height = True
        try:
            other = "targets" if key == "inputs" else "inputs"
            self._set_panel_height(other, height)
            self._set_panel_height(key, height)
            self._normal_input_height = height
            self._save_preferences()
        finally:
            self._syncing_height = False

    def _sync_compare_footer(self, height):
        """双列表按钮行使用相同行高；离开对比模式不改变原来的单列表布局。"""
        height = height if self.operation.currentData() == "compare" else 0
        if self._compare_footer_space.sizeHint().height() != height:
            self._compare_footer_space.changeSize(0, height, QSizePolicy.Minimum, QSizePolicy.Fixed)
            self.inputs.action_layout.invalidate()

    def _build_list(self, root, title, description, key, minimum_height=200):
        """装配多选列表，外部拖放复用既有字典列表组件。"""
        card, layout = create_capture_card(self.content, title, description)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        for label in card.findChildren(QLabel):
            label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        card.layout().setStretch(card.layout().count() - 1, 1)
        card.layout().setAlignment(Qt.AlignTop)
        widget, _, _ = add_source_file_list(
            card, layout, lambda paths: self._append_paths(key, paths),
            lambda: self._choose_inputs(key), lambda: self._remove_inputs(key),
            "拖入文本文件或文件夹（递归查找 TXT/LST/DIC/WORDLIST）；Ctrl/Shift 可多选，Delete 只移除引用。",
            lambda: self._clear_inputs(key), minimum_height=minimum_height,
            can_edit=self._can_edit_inputs)
        widget.setContextMenuPolicy(Qt.CustomContextMenu)
        widget.customContextMenuRequested.connect(lambda position: self._source_menu(widget, position))
        root.addWidget(card)
        panel = widget.parentWidget()
        self._panels[key] = panel
        self._list_action_buttons[key] = widget.action_buttons
        if key == "inputs":
            self.input_panel = panel
            self._input_action_buttons = widget.action_buttons
        return card, widget

    def _source_menu(self, widget, position):
        """定位右击的确切文件，运行和恢复期间也允许只读查看所在位置。"""
        from modules.dialog_theme import create_themed_menu, detect_light_theme
        from modules.platform_services.windows_shortcuts import select_file_in_explorer
        item = widget.itemAt(position)
        if item is None:
            return
        path = str(item.data(Qt.UserRole) or "")
        if not path:
            return
        menu = create_themed_menu(widget, detect_light_theme(widget))
        try:
            locate = menu.addAction("打开文件所在位置")
            if menu.exec(widget.viewport().mapToGlobal(position)) == locate:
                try:
                    select_file_in_explorer(Path(path))
                except (OSError, ValueError) as exc:
                    MessageDialog("定位字典失败", str(exc), self.window()).exec()
        finally:
            menu.deleteLater()

    def _load_preferences(self):
        data = self.service.preferences
        self._normal_input_height = data["input_table_height"]
        for key in self._panels:
            self._set_panel_height(key, self._normal_input_height)
        for key in ("operation", "split_mode", "performance", "after_action"):
            widget = getattr(self, key)
            widget.setCurrentIndex(widget.findData(data[key]))
        for key in ("memory_mb", "split_parts", "split_size_mb", "min_length", "max_length"):
            getattr(self, key).setValue(data[key])
        self.min_length.setMaximum(data["max_length"])
        self.max_length.setMinimum(data["min_length"])
        for key in ("filter_length", "filter_chinese", "compare_inner_dedup", "save_removed"):
            getattr(self, key).setChecked(data[key])
        prefer_large = bool(data.get("dedup_prefer_large", True))
        self.dedup_keep_large.setChecked(prefer_large)
        self.dedup_keep_small.setChecked(not prefer_large)
        for key in ("inputs", "targets"):
            widget = getattr(self, key)
            widget.clear()
            for path in data[key]:
                shown = CaptureSettingsManager.conversion_path(path)
                item = QListWidgetItem(Path(shown).name, widget)
                item.setData(Qt.UserRole, shown)
                item.setToolTip(shown)
        for key in ("inputs", "targets"):
            widget = getattr(self, key)
            widget.doItemsLayout()
            widget.viewport().update()
        self.output_dir.setText(CaptureSettingsManager.conversion_path(data["output_dir"]))
        self._update_mode()

    def collect_preferences(self):
        """收集视图输入，规范化和持久化统一交给服务。"""
        data = {key: getattr(self, key).value() for key in ("memory_mb", "split_parts", "split_size_mb", "min_length", "max_length")}
        data.update({key: getattr(self, key).isChecked() for key in ("filter_length", "filter_chinese", "compare_inner_dedup", "save_removed")})
        data["dedup_prefer_large"] = bool(self.dedup_keep_large.isChecked())
        data.update(operation=self.operation.currentData(), split_mode=self.split_mode.currentData(),
                    target=self.service.preferences.get("target", "") if self.service.has_resume else "",
                    after_action=self.after_action.currentData(),
                    resume_dir=self.service.preferences.get("resume_dir", ""),
                    output_dir=self.output_dir.text().strip(),
                    performance=self.performance.currentData(), splitter_sizes=self.service.preferences["splitter_sizes"],
                     input_table_height=self._normal_input_height)
        for key in ("inputs", "targets"):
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
        self.storage_hint.setText(
            "去重会生成较多中间文件。每 1 GB 字典建议预留约 6 GB 可用空间；"
            "保存核对内容或多次分区时可能需要更多，并非固定最低值。"
            "完成或取消后清理临时文件，暂停时保留。"
            if mode in ("auto", "merge") else
            "处理中会生成中间文件，请为结果和临时文件预留足够的可用空间。")
        filtering = mode in ("auto", "merge", "compare", "filter")
        if mode == "filter":
            self.storage_hint.setText("过滤时边读边写结果，不生成去重分区；请为结果预留接近原字典总大小的可用空间。暂停保留进度，完成或取消后清理临时文件。")
        self.save_removed.setText("保存过滤内容（用于核对）" if mode == "filter" else "保存重复及过滤内容（用于核对）")
        self.save_removed.setVisible(filtering)
        self.save_removed.setEnabled(filtering and not self.service.is_busy and not self.service.has_resume)
        self.dedup_keep_large.setVisible(mode != "filter")
        self.dedup_keep_small.setVisible(mode != "filter")
        self.filter_length.setEnabled(filtering)
        self.filter_chinese.setEnabled(filtering)
        self.min_length.setEnabled(filtering and self.filter_length.isChecked())
        self.max_length.setEnabled(filtering and self.filter_length.isChecked())
        instructions = {
            "concatenate": "按列表顺序把多个字典合成一份，保留重复密码，结果另存，原文件不变。",
            "merge": "将多个字典合成一份，每个密码只保留一次，结果另存，原文件不变。",
            "auto": "分别去重多个字典，重复密码按优先保留设置只保留一次，每份另存结果，原文件不变。",
            "split": "把每个字典拆成多个小文件，可按份数或每份大小拆分，原文件不变。",
            "compare": "去掉每个目标字典中参考字典里已有的密码，每份目标另存到输出目录，原文件不变。",
            "filter": "只按勾选的位数、汉字规则过滤；保留重复内容及原顺序，每份字典另存结果，原文件不变。",
        }
        self.rules.setText(instructions[mode])
        compare = mode == "compare"
        if compare != self._compare_layout:
            self._compare_layout = compare
            if compare:
                self.options_layout.removeWidget(self.target_card)
                self.options_layout.removeWidget(self.options_card)
                self.pair.addWidget(self.target_card, 1)
                self.pair.setStretch(self.pair.indexOf(self.input_card), 1)
                self.pair.setStretch(self.pair.indexOf(self.target_card), 1)
                self.pair.setStretch(self.pair.indexOf(self.options), 0)
                self.options.hide()
                self._content_layout.insertWidget(2, self.options_card)
                # 跨布局搬运会暂隐卡片，目标卡由下方 setVisible 统一处理，输出卡在此显式恢复。
                self.options_card.show()
            else:
                self._content_layout.removeWidget(self.options_card)
                self.pair.removeWidget(self.target_card)
                self.options.show()
                self.options_layout.addWidget(self.target_card, 0, Qt.AlignTop)
                self.options_layout.addWidget(self.options_card, 1)
                self.options_card.show()
                self.pair.setStretch(self.pair.indexOf(self.input_card), 1)
                self.pair.setStretch(self.pair.indexOf(self.options), 1)
        self.target_card.setVisible(compare)
        self.compare_inner_dedup.setVisible(compare)
        self._sync_compare_footer(self.compare_inner_dedup.heightForWidth(self.compare_inner_dedup.width()))
        self.input_card.findChild(QLabel, "captureGroupTitle").setText("参考字典（只读）" if compare else "待处理字典")
        if compare:
            if self.performance.parent() is not self.inline_container:
                self.perf_row.removeWidget(self.performance)
                self.mem_row.removeWidget(self.memory_mb)
                self.output_row.removeWidget(self.output_dir)
                self.output_row.removeWidget(self.output_button)
                set_row_visible(self.perf_row, False)
                set_row_visible(self.mem_row, False)
                set_row_visible(self.output_row, False)
                self.inline_layout.addWidget(self.inline_perf_label)
                self.inline_layout.addWidget(self.performance)
                self.inline_layout.addWidget(self.inline_mem_label)
                self.inline_layout.addWidget(self.memory_mb)
                self.inline_layout.addWidget(self.inline_out_label)
                self.inline_layout.addWidget(self.output_dir, 1)
                self.inline_layout.addWidget(self.output_button)
                self.inline_container.show()
                self.performance.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
                self.memory_mb.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        else:
            if self.performance.parent() is self.inline_container:
                self.inline_layout.removeWidget(self.performance)
                self.inline_layout.removeWidget(self.memory_mb)
                self.inline_layout.removeWidget(self.output_dir)
                self.inline_layout.removeWidget(self.output_button)
                self.inline_layout.removeWidget(self.inline_perf_label)
                self.inline_layout.removeWidget(self.inline_mem_label)
                self.inline_layout.removeWidget(self.inline_out_label)
                self.inline_container.hide()
                self.perf_row.addWidget(self.performance, 1)
                self.mem_row.addWidget(self.memory_mb, 1)
                self.output_row.addWidget(self.output_dir, 1)
                self.output_row.addWidget(self.output_button)
                set_row_visible(self.perf_row, True)
                set_row_visible(self.mem_row, True)
                set_row_visible(self.output_row, True)
                self.performance.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                self.memory_mb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            else:
                set_row_visible(self.perf_row, True)
                set_row_visible(self.mem_row, True)
                set_row_visible(self.output_row, True)
        if compare:
            if not self._options_header_shown:
                card_layout = self.options_card.layout()
                if self._options_title:
                    card_layout.removeWidget(self._options_title)
                if self._options_desc:
                    card_layout.removeWidget(self._options_desc)
                self._options_header_layout.addWidget(self._options_title)
                if self._options_desc:
                    self._options_header_layout.addWidget(self._options_desc, 1)
                    self._options_desc.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    self._options_desc.setWordWrap(False)
                card_layout.insertWidget(0, self._options_header_row)
                self._options_header_row.show()
                self._options_header_shown = True
            for key in ("inputs", "targets"):
                panel = self._panels[key]
                panel.minimum_panel_height = 160
                if panel.panel_height is not None and panel.panel_height > 160:
                    if self._pre_compare_height is None:
                        self._pre_compare_height = panel.panel_height
                    self._set_panel_height(key, 160)
                    self._normal_input_height = 160
        else:
            if self._options_header_shown:
                card_layout = self.options_card.layout()
                card_layout.removeWidget(self._options_header_row)
                self._options_header_layout.removeWidget(self._options_title)
                if self._options_desc:
                    self._options_header_layout.removeWidget(self._options_desc)
                card_layout.insertWidget(0, self._options_title)
                if self._options_desc:
                    card_layout.insertWidget(1, self._options_desc)
                    self._options_desc.setAlignment(Qt.AlignLeft | Qt.AlignTop)
                    self._options_desc.setWordWrap(True)
                self._options_header_row.hide()
                self._options_header_shown = False
            for key in ("inputs", "targets"):
                self._panels[key].minimum_panel_height = 200
            if self._pre_compare_height is not None:
                # 只恢复进入对比前暂存的值；用户在对比中亲手拖过则保留最新选择。
                if all(self._panels[key].panel_height == 160 for key in ("inputs", "targets")):
                    for key in ("inputs", "targets"):
                        self._set_panel_height(key, self._pre_compare_height)
                    self._normal_input_height = self._pre_compare_height
                self._pre_compare_height = None
        split = self.operation.currentData() == "split"
        size = self.split_mode.currentData() == "size"
        for row, visible in zip(self.split_rows, (split, split and not size, split and size)):
            set_row_visible(row, visible)
        self.storage_hint.setVisible(filtering)
        if self._options_desc:
            self._options_desc.setVisible(filtering)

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
        if not self._can_edit_inputs():
            return False
        widget = getattr(self, key)
        if any(Path(path).is_dir() for path in paths):
            return self.service.import_paths_async(key, paths)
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
        if not self._can_edit_inputs():
            return
        widget = getattr(self, key)
        for item in widget.selectedItems():
            widget.takeItem(widget.row(item))
        self._save_preferences()

    @Slot(object)
    def _reload_source_lists(self, data):
        """后台目录扫描落盘后同步两份来源列表，不重建其他控件或重复保存。"""
        if self._disposed:
            return
        for key in ("inputs", "targets"):
            widget = getattr(self, key)
            paths = [str(CaptureSettingsManager.conversion_path(path)) for path in data[key]]
            if paths == [widget.item(i).data(Qt.UserRole) for i in range(widget.count())]:
                continue
            widget.setUpdatesEnabled(False)
            try:
                widget.clear()
                for path in paths:
                    item = QListWidgetItem(Path(path).name, widget)
                    item.setData(Qt.UserRole, path)
                    item.setToolTip(path)
                widget.doItemsLayout()
            finally:
                widget.setUpdatesEnabled(True)

    def _clear_inputs(self, key):
        """只清空引用，运行期间拒绝修改冻结列表。"""
        if self._can_edit_inputs():
            getattr(self, key).clear()
            self._save_preferences()

    def _can_edit_inputs(self):
        return not self.service.is_busy and not self.service.has_resume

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

    def _pause_or_resume(self):
        """运行中请求暂停；恢复态复用同一位置继续冻结任务。"""
        if self.service.has_resume and not self.service.is_busy:
            self._start()
        else:
            self.service.pause_async()

    def _confirm_cancel(self):
        """用户明确确认后才放弃任务，实际清理由常驻服务负责。"""
        if not (self.service.has_running_task or self.service.has_resume):
            return
        dialog = ConfirmDialog(
            "取消字典任务",
            "确定要放弃本次字典任务吗？\n\n"
            "取消后将删除本次任务的临时文件和已保存进度，之后不能继续；"
            "原始字典和以前生成的结果不会删除。",
            self.window(), yes_text="确认取消任务", no_text="保留任务",
        )
        if dialog.exec() == ConfirmDialog.Accepted:
            self.service.stop_async()

    @Slot(object)
    def apply_snapshot(self, snapshot):
        """按常驻快照回放进度和终局；不执行文件处理，不重复累积日志。"""
        busy = self.service.is_busy
        resumable = self.service.has_resume
        running = self.service.has_running_task and snapshot["state"] == "running"
        resume_ready = resumable and not busy
        locked = busy or resumable
        self.mode_card.setEnabled(not locked)
        self.compare_inner_dedup.setEnabled(not locked)
        self.options_card.setEnabled(True)
        for widget in (self.output_dir, self.output_button, self.split_mode, self.split_parts, self.split_size_mb):
            widget.setEnabled(not locked)
        for widget in (self.performance, self.memory_mb):
            widget.setEnabled(not busy)
        self.after_action.setEnabled(not self.service._shutting_down)
        self.save_removed.setEnabled(not locked and self.operation.currentData() in ("auto", "merge", "compare", "filter"))
        for buttons in self._list_action_buttons.values():
            for button in buttons:
                button.setEnabled(not locked)
        self.start_button.setEnabled(not busy and not resumable)
        self.start_button.setText("开始处理")
        self.pause_button.setEnabled((running and resumable) or resume_ready)
        self.pause_button.setText(
            "继续" if resume_ready else
            "正在暂停" if snapshot["state"] == "pausing" else "暂停")
        self.stop_button.setEnabled(running or resume_ready)
        self.stop_button.setText("正在取消" if snapshot["state"] == "stopping" else "取消任务")
        total = max(0, int(snapshot["total"]))
        current = max(0, int(snapshot["current"]))
        self.progress.setVisible(self.service.has_running_task or resumable)
        self.progress.setRange(0, 10000 if total else 0)
        if total:
            self.progress.setValue(min(10000, current * 10000 // total))
        text = f"{snapshot['phase']}\n{snapshot['detail']}".strip()
        result = snapshot["result"]
        if result:
            text += (f"\n读取 {result['input_lines']} 行，输出 {result['output_lines']} 行，"
                     f"移除 {result['removed_lines']} 行；{len(result['files'])} 个文件，"
                      f"耗时 {format_duration_hms(result['elapsed_seconds'])}。\n{result['output_dir']}")
            if "filtered_lines" in result:
                text += f"\n规则过滤 {result['filtered_lines']} 行，重复移除 {result['duplicate_lines']} 行。"
            from modules.crack_services.wordlist_summary import skipped_summary
            text += "\n" + skipped_summary(result)
        self.status.setText(text)
        working = bool(self.service.working_directory)
        in_progress = self.service.has_resume and not bool(result)
        self.open_button.setText("打开工作中目录" if in_progress else "打开结果目录")
        self.open_button.setEnabled(working)

    def _open_result(self):
        try:
            self.service.open_directory_async()
        except (OSError, ValueError) as exc:
            MessageDialog("打开目录失败", str(exc), self.window()).exec()

    @Slot(str, str)
    def _directory_opened(self, directory, error):
        """仅主线程显示明确失败；系统收到打开请求不等于 Explorer 已绘制完成。"""
        if error:
            MessageDialog("打开目录失败", error, self.window()).exec()

    def dispose(self):
        """断开长期服务订阅；页面消失不会停止任务。"""
        if self._disposed:
            return
        self._disposed = True
        for panel in getattr(self, "_panels", {}).values():
            panel.removeEventFilter(self)
        if self._height_window is not None:
            self._height_window.removeEventFilter(self)
            self._height_window = None
        self.service.snapshotChanged.disconnect(self.apply_snapshot)
        self.service.preferencesChanged.disconnect(self._reload_source_lists)
        self.service.messageGenerated.disconnect(self._append_message)
        self.service.directoryOpened.disconnect(self._directory_opened)
        self.stop_button.clicked.disconnect(self._confirm_cancel)
        self.pause_button.clicked.disconnect(self._pause_or_resume)
