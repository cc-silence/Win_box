"""握手包格式转换视图；复用公共路径列表、卡片及独立信息面板。"""

from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLayout, QLineEdit, QListWidgetItem, QProgressBar, QSizePolicy, QSplitter, QStyle, QStyleOptionButton, QVBoxLayout, QWidget

from modules.common_widgets.bounce_scroll_area import BounceScrollArea
from modules.common_widgets.common_dialogs import MessageDialog
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.hash_import import supported_file_patterns
from modules.main_pages.page_action_buttons import create_page_icon_button, create_page_text_button
from ..ui_helpers import create_capture_card, create_path_row
from .crack_settings_page import add_source_file_list


class ConversionPage(QWidget):
    """仅提交偏好与任务动作；页面释放不停止常驻转换。"""

    def __init__(self, owner, parent=None, info_panel=None):
        super().__init__(parent)
        self.service = owner.handshake_conversion
        self._disposed = False
        self._last_message = 0
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.splitter = QSplitter(Qt.Horizontal, self)
        self.splitter.setHandleWidth(5)
        self.splitter.setChildrenCollapsible(False)
        root.addWidget(self.splitter)
        left = QWidget(self.splitter)
        outer = QVBoxLayout(left)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = BounceScrollArea(left)
        self.scroll.setObjectName("captureScrollArea")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(BounceScrollArea.NoFrame)
        self.content = QWidget(self.scroll)
        self.scroll.setWidget(self.content)
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.setSizeConstraint(QLayout.SetMinimumSize)
        outer.addWidget(self.scroll, 1)
        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        layout.addLayout(input_row, 1)
        card, form = create_capture_card(self.content, "添加握手包",
            "支持从资源管理器拖入多个本地文件。")
        self.input_card = card
        for growing in (card,):
            policy = growing.sizePolicy()
            policy.setVerticalPolicy(QSizePolicy.Expanding)
            growing.setSizePolicy(policy)
        self.inputs, self.add_button, self.remove_button = add_source_file_list(
            card, form, self._append_paths, self._choose_inputs, self._remove_inputs,
            "可拖入多个本地文件或多选添加；Ctrl/Shift 可多选，Delete 移除引用，不删除源文件。HCCAP 暂不支持。",
            self._clear_inputs)
        self.inputs.viewport().installEventFilter(self)
        self.input_panel = self.inputs.parentWidget()
        form.setStretch(0, 1)
        card.layout().setStretch(card.layout().count() - 1, 1)
        input_row.addWidget(card, 1)
        card, form = create_capture_card(self.content, "输出格式（可多选）",
            "勾选需要的格式，开始转换时会自动检查。")
        self.format_card = card
        policy = card.sizePolicy()
        policy.setVerticalPolicy(QSizePolicy.Expanding)
        card.setSizePolicy(policy)
        self.formats = {}
        for fmt, label, tip in (
            ("22000", "HC22000 / 22000", "用于本软件或新版 Hashcat 跑包，通常选这个。不完整的包可能无法转换。"),
            ("hccapx", "HCCAPX（旧版兼容）", "只有其他旧版软件要求时才选。仅有 PMKID 的包无法转换成此格式。"),
            ("cap", "CAP", "需要按信号拆成单独的原始包时选。只接受 CAP/PCAP 来源，不能从 22000 还原。"),
            ("pcap", "PCAP", "其他软件需要 PCAP 文件时选。只接受 CAP/PCAP 来源，可与 CAP 同时导出。"),
            ("pcapng", "PCAPNG", "需要拆分原来的 PCAPNG 包时选，每个信号分别保存。只接受 PCAPNG 来源。"),
        ):
            checkbox = QCheckBox(label, card)
            checkbox.setToolTip(tip)
            self.formats[fmt] = checkbox
            form.addWidget(checkbox)
        self.capability = QLabel("可先检查支持的格式，也可以直接开始转换。", card)
        self.capability.setObjectName("captureDescription")
        self.capability.setWordWrap(True)
        form.addWidget(self.capability)
        form.addStretch(1)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.probe_button = create_page_text_button(card, "检查格式", "只检查文件能输出哪些格式，不生成正式结果文件。不是开始转换的必要步骤。")
        self.start_button = create_page_text_button(card, "开始转换", "自动检查所选格式并保存转换结果；同名结果文件替换，不修改输入原文件。")
        self.stop_button = create_page_text_button(card, "停止", "停止本次转换或检查。已保存的结果会保留，尚未完成的部分不会保存，原文件不变。")
        self.open_button = create_page_text_button(card, "结果目录", "打开本次已保存结果的根目录。")
        for button in (self.probe_button, self.start_button, self.stop_button, self.open_button):
            button.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
            actions.addWidget(button)
        actions.addStretch(1)
        form.addLayout(actions)
        input_row.addWidget(card, 0)
        self._format_actions = actions
        self._format_form = form
        self.format_card.installEventFilter(self)
        card, form = create_capture_card(self.content, "保存位置")
        self.output_card = card
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.output_dir = QLineEdit(card)
        self.output_dir.setObjectName("captureLineEdit")
        self.output_button = create_page_icon_button(self, ":/icons/images/icons/cil-folder-open.png", "选择本地输出根目录，建议使用较短路径。")
        form.addLayout(create_path_row(card, "输出目录", self.output_dir, self.output_button,
            "选择路径较短的本地文件夹，完整路径不能超过 100 个字符。结果按原包名称分文件夹、按信号名称保存。同名结果会被覆盖；想保留上次结果，请换一个文件夹。原始包不会修改。"))
        layout.addWidget(card)
        layout.addStretch(0)
        self.status = QLabel(left)
        self.status.setObjectName("captureDescription")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.progress = QProgressBar(left)
        self.progress.setObjectName("captureProgressBar")
        outer.addWidget(self.progress)
        if info_panel is None:
            from modules.main_pages.info_panel import InfoPanel
            info_panel = InfoPanel(self, floating_zoom_controls=True, color_success_messages=True)
        self.info_panel = info_panel
        info_panel.setMinimumWidth(240)
        info_panel.setMaximumWidth(16777215)
        self.splitter.addWidget(left)
        self.splitter.addWidget(info_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        data = self.service.preferences
        self._apply_panel_height(data["input_table_height"])
        layout.setStretch(0, 1)
        layout.setStretch(2, 0)
        layout.setStretch(2, int(data["input_table_height"] is not None))
        self.input_panel.heightChanged.connect(self._save)
        self.splitter.setSizes(data["splitter_sizes"])
        for path in data["inputs"]:
            shown = CaptureSettingsManager.conversion_path(path)
            item = QListWidgetItem(Path(shown).name, self.inputs)
            item.setData(Qt.UserRole, shown)
            item.setToolTip(shown)
        self.output_dir.setText(CaptureSettingsManager.conversion_path(data["output_dir"]))
        for fmt, checkbox in self.formats.items():
            checkbox.setChecked(fmt in data["formats"])
            checkbox.toggled.connect(self._save)
        self.output_dir.editingFinished.connect(self._save)
        self.output_button.clicked.connect(self._choose_output)
        self.splitter.splitterMoved.connect(self._save_layout)
        self.probe_button.clicked.connect(lambda: self._start(True))
        self.start_button.clicked.connect(lambda: self._start(False))
        self.stop_button.clicked.connect(self.service.stop_async)
        self.open_button.clicked.connect(self._open_result)
        self.service.snapshotChanged.connect(self.apply_snapshot)
        self.service.messageGenerated.connect(self._append_message)
        for message in self.service.messages:
            self._append_message(*message)
        self.apply_snapshot(self.service.snapshot)

    def _apply_panel_height(self, height):
        """显式高度只作最小值，窗口增高时列表继续伸展；None 仍为完全填充。"""
        self.input_panel.set_panel_height(height)
        if height is None:
            return
        explicit = self.input_panel.panel_height
        self.inputs.setMinimumHeight(explicit)
        self.inputs.setMaximumHeight(16777215)
        self.input_panel.setMinimumHeight(explicit + self.input_panel.handle.height())
        self.input_panel.setMaximumHeight(16777215)
        self.input_panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def refresh_layout_metrics(self):
        """按当前字体和样式内容区约束单行按钮；仅来源卡接收剩余宽度。"""
        self.format_card.ensurePolished()
        width = 0
        buttons = (self.probe_button, self.start_button, self.stop_button, self.open_button)
        for button in buttons:
            button.ensurePolished()
            option = QStyleOptionButton()
            button.initStyleOption(option)
            contents = button.style().subElementRect(QStyle.SE_PushButtonContents, option, button)
            text = button.fontMetrics().size(Qt.TextShowMnemonic, button.text())
            required = max(button.sizeHint().width(), button.minimumSizeHint().width(),
                           text.width() + option.rect.width() - contents.width())
            if button.minimumWidth() != required:
                button.setMinimumWidth(required)
            width += required
        width += (len(buttons) - 1) * self._format_actions.spacing()
        # QFrame 的样式边框不在 QLayout.contentsMargins() 内，必须另外计入。
        for margins in (self._format_actions.contentsMargins(), self._format_form.contentsMargins(),
                        self.format_card.layout().contentsMargins(), self.format_card.contentsMargins()):
            width += margins.left() + margins.right()
        if self.format_card.minimumWidth() != width or self.format_card.maximumWidth() != width:
            self.format_card.setFixedWidth(width)

    def eventFilter(self, watched, event):
        """文件 URL 拖放追加为路径，拒绝远程 URL；文件校验留在后台。"""
        if watched is self.format_card and event.type() == QEvent.LayoutRequest:
            self.refresh_layout_metrics()
        if watched is self.inputs.viewport() and event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            mime = event.mimeData()
            if mime.hasUrls():
                urls = mime.urls()
                paths = [url.toLocalFile() for url in urls if url.isLocalFile() and not url.host()]
                if self.service.is_busy or len(paths) != len(urls) or not paths:
                    event.ignore()
                else:
                    if event.type() == QEvent.Drop:
                        self._append_paths(paths)
                    event.setDropAction(Qt.CopyAction)
                    event.accept()
                return True
        return super().eventFilter(watched, event)

    def _choose_inputs(self):
        """多选本地来源；取消选择保持当前列表。"""
        directory = str(Path.home())
        for shown in reversed(self.collect_preferences()["inputs"]):
            path = Path(shown)
            if path.exists():
                directory = str(path.parent if path.is_file() else path)
                break
        paths, _ = QFileDialog.getOpenFileNames(
            self.window(), "批量添加握手包", directory,
            "支持的格式 (" + " ".join(supported_file_patterns()) + ");;所有文件 (*.*)")
        if paths:
            self._append_paths(paths)

    def _append_paths(self, paths):
        """批量追加路径并去重；文件内容与能力仍由后台核验。"""
        if self.service.is_busy:
            return False
        seen = set(self.collect_preferences()["inputs"])
        for path in paths:
            shown = str(path).strip().replace("/", "\\")
            if not shown or shown in seen:
                continue
            item = QListWidgetItem(Path(shown).name, self.inputs)
            item.setData(Qt.UserRole, shown)
            item.setToolTip(shown)
            seen.add(shown)
        return self._save()

    def _remove_inputs(self):
        """移除选中的来源引用并使旧能力检查失效，不修改磁盘文件。"""
        if self.service.is_busy:
            return
        for item in self.inputs.selectedItems():
            self.inputs.takeItem(self.inputs.row(item))
        self._save()

    def collect_preferences(self):
        """收集当前表单，布局从独立保存的服务偏好读取。"""
        return dict(inputs=[self.inputs.item(index).data(Qt.UserRole) for index in range(self.inputs.count())], output_dir=self.output_dir.text().strip(),
                    formats=[fmt for fmt, box in self.formats.items() if box.isChecked()],
                    splitter_sizes=self.service.preferences["splitter_sizes"],
                    input_table_height=self.input_panel.panel_height)

    def _clear_inputs(self):
        """清空来源引用并使能力检查失效，不删除磁盘文件。"""
        if not self.service.is_busy:
            self.inputs.clear()
            self._save()

    def _save(self, *_):
        # 显式高度只作最小值，两卡始终随主窗口增高而伸展。
        self.content.layout().setStretch(0, 1)
        self.content.layout().setStretch(2, 0)
        self._apply_panel_height(self.input_panel.panel_height)
        try:
            self.service.set_preferences(self.collect_preferences())
        except (OSError, ValueError) as exc:
            self.service.log(f"转换设置未保存：{exc}", "error")
            return False
        self.apply_snapshot(self.service.snapshot)
        return True

    def _save_layout(self, *_):
        data = self.service.preferences
        data["splitter_sizes"] = self.splitter.sizes()
        try:
            self.service.set_preferences(data)
        except (OSError, ValueError) as exc:
            self.service.log(f"面板比例未保存：{exc}", "error")

    def _choose_output(self):
        path = QFileDialog.getExistingDirectory(self.window(), "选择转换结果目录", self.output_dir.text())
        if path:
            self.output_dir.setText(path)
            self._save()

    def _start(self, probe):
        if not self._save():
            return
        try:
            self.service.start_async(probe=probe)
        except (OSError, ValueError) as exc:
            MessageDialog("无法开始转换", str(exc), self.window()).exec()

    @Slot(int, str, str)
    def _append_message(self, number, text, level):
        if number > self._last_message:
            self._last_message = number
            self.info_panel.append_info(text, level)

    @Slot(object)
    def apply_snapshot(self, snapshot):
        """回放活动及格式能力；原始文件变化的复核在后台执行。"""
        busy = self.service.is_busy
        self.input_card.setEnabled(not busy)
        self.output_card.setEnabled(not busy)
        capabilities = self.service.capabilities
        for fmt, box in self.formats.items():
            enabled = capabilities is None or bool(capabilities.get(fmt))
            box.setEnabled(enabled and not busy)
            if capabilities is not None and not enabled and box.isChecked() and not busy:
                with QSignalBlocker(box):
                    box.setChecked(False)
        self.capability.setText("可用格式：" + "、".join(fmt.upper() for fmt, ok in capabilities.items() if ok)
                               if capabilities and any(capabilities.values()) else
                               "可先检查支持的格式，也可以直接开始转换。" if capabilities is None else
                                "没有可用的格式，请查看右侧原因。")
        self.probe_button.setEnabled(not busy and bool(self.inputs.count()))
        selected = [fmt for fmt, box in self.formats.items() if box.isChecked()]
        self.start_button.setEnabled(not busy and bool(self.inputs.count()) and bool(selected)
                                     and (capabilities is None or all(capabilities.get(fmt) for fmt in selected)))
        self.stop_button.setEnabled(busy and snapshot["state"] == "running")
        self.status.setText((snapshot["phase"] + "\n" + snapshot["detail"]).strip())
        self.status.setVisible(bool(self.status.text()))
        self.progress.setVisible(busy)
        self.progress.setRange(0, max(0, snapshot["total"]))
        self.progress.setValue(snapshot["current"])
        result = snapshot["result"]
        self.open_button.setEnabled(not busy and bool((result and result.get("files")) or self.output_dir.text().strip()))

    def _open_result(self):
        result = self.service.snapshot["result"]
        directory = result.get("output_dir", "") if result and result.get("files") else self.output_dir.text().strip()
        if not directory or not Path(directory).is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(directory)):
            MessageDialog("结果目录不可用", "请检查结果目录是否被移动或删除。", self.window()).exec()

    def dispose(self):
        """仅断开长期订阅，正在运行的任务由服务继续管理。"""
        if not self._disposed:
            self._disposed = True
            self.service.snapshotChanged.disconnect(self.apply_snapshot)
            self.service.messageGenerated.disconnect(self._append_message)
            self.stop_button.clicked.disconnect(self.service.stop_async)
