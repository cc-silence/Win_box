"""跑包设置页：hashcat 路径、设备、字典、档位与保存目录。"""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from modules.main_pages.page_action_buttons import create_page_icon_button, create_page_text_button
from modules.main_pages.packet_capture.ui_helpers import (
    create_capture_card,
    create_form_row,
    create_path_row,
)
from modules.main_pages.packet_capture.openwrt.resource_picker import OpenWrtResourcePicker


_WORKLOAD_LABELS = ("节能", "标准", "高性能", "极限（可能卡顿）")


class CrackSettingsPage(QWidget):
    """跑包纯设置页，无信息窗口。

    参数 service 是跑包常驻服务（探测与基准走后台线程）；settings 是标准化
    crack 配置。字典顺序即跑包顺序，拖拽排序；页面只收集配置，不启动 hashcat。
    """

    settingsChanged = Signal()
    actionRequested = Signal(str)

    def __init__(self, service, settings, info_panel=None, parent=None):
        super().__init__(parent)
        self.service = service
        self.resource_picker = OpenWrtResourcePicker(self)
        self.setObjectName("crackSettingsPage")
        self.setFocusPolicy(Qt.StrongFocus)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        from modules.common_widgets.bounce_scroll_area import BounceScrollArea
        self.scroll_area = BounceScrollArea(self)
        self.scroll_area.setObjectName("captureScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(BounceScrollArea.NoFrame)
        content = QWidget(self.scroll_area)
        content.setObjectName("crackSettingsContent")
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        self.scroll_area.setWidget(content)
        self.info_panel = info_panel
        self.settings_splitter = None
        if self.info_panel is not None:
            from PySide6.QtWidgets import QSplitter

            splitter = QSplitter(Qt.Horizontal, self)
            self.settings_splitter = splitter
            splitter.setHandleWidth(5)
            splitter.setChildrenCollapsible(False)
            splitter.addWidget(self.scroll_area)
            self.info_panel.setMinimumWidth(275)
            self.info_panel.setMaximumWidth(16777215)
            splitter.addWidget(self.info_panel)
            splitter.setStretchFactor(0, 1)
            splitter.setStretchFactor(1, 1)
            splitter.setSizes(settings.get("settings_splitter_sizes", [825, 375]))
            splitter.splitterMoved.connect(lambda *_: self.settingsChanged.emit())
            outer.addWidget(splitter)
        else:
            outer.addWidget(self.scroll_area, 3)

        self._build_hashcat_card(content, root)
        self._build_device_card(content, root)
        self._build_dictionary_card(content, root)
        self._build_run_card(content, root)
        self._build_mask_card(content, root)
        root.addStretch(1)

        self.load_settings(settings)
        service.devicesChanged.connect(self._apply_devices)
        service.snapshotChanged.connect(self._apply_busy_state)
        self._apply_busy_state(service.snapshot)

    # ---------------- 卡片 ----------------

    def _build_hashcat_card(self, parent, root):
        card, layout = create_capture_card(
            parent, "hashcat 本体",
            "GPU 跑包引擎。CPU 使用内置后端，不需要此程序；检测与性能测试按当前计算模式执行。",
        )
        self.hashcat_path = QLineEdit(card)
        self.hashcat_path.setObjectName("captureLineEdit")
        self.hashcat_button = create_page_icon_button(card, ":/icons/images/icons/cil-folder-open.png", "选择 hashcat.exe。")
        layout.addLayout(create_path_row(card, "程序路径", self.hashcat_path, self.hashcat_button, "hashcat.exe 的位置；默认用 WinBox 自带的。"))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.probe_button = create_page_text_button(self, "检测设备", "CPU 执行内置后端自检；GPU 读取 Hashcat 设备列表。")
        self.bench_button = create_page_text_button(self, "性能测试", "CPU 测约两秒的实际 PMKID 校验吞吐；GPU 跑 Hashcat 22000 基准。速度不能直接跨后端比较。")
        row.addWidget(self.probe_button)
        row.addWidget(self.bench_button)
        layout.addLayout(row)
        root.addWidget(card)
        self.hashcat_path.editingFinished.connect(self._on_hashcat_changed)
        self.hashcat_button.clicked.connect(self._choose_hashcat)
        self.probe_button.clicked.connect(lambda: self.actionRequested.emit("probe_devices"))
        self.bench_button.clicked.connect(lambda: self.actionRequested.emit("benchmark"))

    def _build_device_card(self, parent, root):
        import os as _os

        card, layout = create_capture_card(
            parent, "计算设备",
            "CPU 内置后端无需 OpenCL，适合小字典，远慢于 GPU。GPU 仍需兼容显卡及计算运行时。",
        )
        self.cpu_radio = QCheckBox("CPU 跑包", card)
        self.cpu_radio.setObjectName("captureCheckBox")
        self.cpu_radio.setToolTip("内置 OpenSSL 后端，支持 PMKID、准确 M2 的 WPA1/WPA2 字典验证。不支持掩码、nonce 修正及密钥版本 3；不支持的输入会明确报错。")
        self.cpu_core_combo = QComboBox(card)
        self.cpu_core_combo.setObjectName("captureComboBox")
        self.cpu_core_combo.addItem("自动（全核）", 0)
        for count in range(1, max(1, min(int(_os.cpu_count() or 4), 64)) + 1):
            self.cpu_core_combo.addItem(f"{count} 核", count)
        self.cpu_core_combo.setToolTip("N 核启动 N 个并行工作线程，由系统调度，不固定物理核心；自动使用可见逻辑处理器，最多 64 个。")
        self.gpu_radio = QCheckBox("GPU 跑包", card)
        self.gpu_radio.setObjectName("captureCheckBox")
        self.gpu_radio.setToolTip("用检测到的兼容显卡跑；右侧选显卡。虚拟显卡不等于可用 CUDA/OpenCL 设备。")
        self.gpu_combo = QComboBox(card)
        self.gpu_combo.setObjectName("captureComboBox")
        self.gpu_combo.setToolTip("一台电脑有多块显卡时选其中一块；自动用第一块。")
        self.compute_group = QButtonGroup(card)
        self.compute_group.setExclusive(True)
        row = QHBoxLayout()
        row.setSpacing(8)
        for radio, combo in ((self.cpu_radio, self.cpu_core_combo), (self.gpu_radio, self.gpu_combo)):
            self.compute_group.addButton(radio)
            row.addWidget(radio)
            combo.setMinimumWidth(160)
            combo.setMaximumWidth(280)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(16)
            row.addWidget(combo)
        row.addStretch(1)
        layout.addLayout(row)
        root.addWidget(card)
        self.compute_group.buttonToggled.connect(self._on_compute_mode_changed)
        self.cpu_core_combo.currentIndexChanged.connect(lambda _index: self.settingsChanged.emit())
        self.gpu_combo.currentIndexChanged.connect(lambda _index: self.settingsChanged.emit())

    def _on_compute_mode_changed(self, button, checked):
        """单选切换时联动下拉可用态。"""

        if checked:
            self._refresh_compute_enabled()
            self.settingsChanged.emit()

    def _on_compute_mode_changed_silent(self):
        """回显时只联动可用态，不触发保存，避免保存-回显循环。"""

        self._refresh_compute_enabled()

    def _refresh_compute_enabled(self):
        cpu = self.cpu_radio.isChecked()
        self.cpu_core_combo.setEnabled(cpu)
        self.gpu_combo.setEnabled(not cpu)
        self.workload_combo.setEnabled(not cpu)

    def _build_dictionary_card(self, parent, root):
        card, layout = create_capture_card(
            parent, "密码字典",
            "按从上到下逐个跑；拖拽排序，不勾选的跳过。字典越大越慢，建议先小后大。",
        )
        self.dict_list = QListWidget(card)
        self.dict_list.setObjectName("crackDictionaryList")
        self.dict_list.setMinimumHeight(240)
        self.dict_list.setDragDropMode(QAbstractItemView.InternalMove)
        self.dict_list.setDefaultDropAction(Qt.MoveAction)
        self.dict_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.dict_list.setToolTip("拖拽调整顺序；勾选启用。顺序即跑包顺序。")
        self.dict_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.dict_list.customContextMenuRequested.connect(self._open_dict_menu)
        layout.addWidget(self.dict_list)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.dict_add_button = create_page_text_button(self, "添加字典", "选择字典文件或 ZIP/7Z/GZ 压缩包，可多选。")
        self.dict_folder_button = create_page_text_button(self, "添加文件夹", "按相对路径排序使用文件夹中的字典；不复制原始文本。")
        self.dict_remove_button = create_page_text_button(self, "移除选中", "移除选中的字典条目，不删文件。")
        row.addWidget(self.dict_add_button)
        row.addWidget(self.dict_folder_button)
        row.addWidget(self.dict_remove_button)
        layout.addLayout(row)
        root.addWidget(card)
        self.dict_list.itemChanged.connect(lambda _item: self.settingsChanged.emit())
        self.dict_list.model().rowsMoved.connect(lambda *_args: self.settingsChanged.emit())
        self.dict_add_button.clicked.connect(self._add_dictionaries)
        self.dict_folder_button.clicked.connect(self._add_dictionary_folder)
        self.dict_remove_button.clicked.connect(self._remove_dictionaries)

    def _build_run_card(self, parent, root):
        card, layout = create_capture_card(parent, "跑包策略", "档位越高越快，机器越卡；掩码为空则只跑字典。")
        self.workload_combo = QComboBox(card)
        self.workload_combo.setObjectName("captureComboBox")
        self.workload_combo.addItems(_WORKLOAD_LABELS)
        self.workload_combo.setToolTip("仅控制 GPU Hashcat 性能档位；CPU 并行度由核心数控制。")
        layout.addLayout(create_form_row(card, "性能档位", self.workload_combo, "hashcat 性能档位。"))
        self.output_dir = QLineEdit(card)
        self.output_dir.setObjectName("captureLineEdit")
        self.output_dir_button = create_page_icon_button(card, ":/icons/images/icons/cil-folder-open.png", "选择跑包结果目录。")
        layout.addLayout(create_path_row(card, "保存目录", self.output_dir, self.output_dir_button, "选择基础目录后会自动使用其下的 winbox跑包 文件夹。"))
        self.auto_open_dir = QCheckBox("跑出密码后打开结果目录", card)
        self.auto_open_dir.setObjectName("captureCheckBox")
        self.auto_open_dir.setToolTip("跑出密码才弹目录；没跑出不打扰。")
        layout.addWidget(self.auto_open_dir)
        root.addWidget(card)
        self.workload_combo.currentIndexChanged.connect(lambda _index: self.settingsChanged.emit())
        self.output_dir.editingFinished.connect(self._normalize_output_dir)
        self.output_dir_button.clicked.connect(lambda: self.resource_picker.choose_output_dir(self.output_dir))
        self.auto_open_dir.toggled.connect(lambda _checked: self.settingsChanged.emit())

    # ---------------- 数据 ----------------

    def _on_hashcat_changed(self):
        self.hashcat_path.setText(self.hashcat_path.text().strip())
        self.settingsChanged.emit()

    def _choose_hashcat(self):
        start = str(Path(self.hashcat_path.text().strip()).parent) if self.hashcat_path.text().strip() else str(Path.home())
        selected, _ = QFileDialog.getOpenFileName(self.window(), "选择 hashcat", start, "hashcat (hashcat.exe);;所有文件 (*.*)")
        if selected:
            self.hashcat_path.setText(selected)
            self.settingsChanged.emit()

    def _apply_devices(self, devices):
        """按探测快照重建显卡下拉，保留用户选择的计算模式。"""

        gpus = [item for item in (devices or ()) if item.kind == "gpu"]
        current = self.gpu_combo.currentData()
        saved = getattr(self, "_saved_gpu_device", "")
        self.gpu_combo.blockSignals(True)
        try:
            self.gpu_combo.clear()
            self.gpu_combo.addItem("自动（第一块）", "")
            for device in gpus:
                self.gpu_combo.addItem(f"{device.name}（{device.backend or 'GPU'}）", device.device_id)
            if saved and self.gpu_combo.findData(saved) < 0:
                self.gpu_combo.addItem(f"设备 {saved}（待检测）", saved)
            for wanted in (current, saved):
                if wanted and self.gpu_combo.findData(wanted) >= 0:
                    self.gpu_combo.setCurrentIndex(self.gpu_combo.findData(wanted))
                    break
        finally:
            self.gpu_combo.blockSignals(False)

    def _apply_busy_state(self, snapshot):
        """按后台状态锁定检测/基准按钮并改字，结束自动恢复；只读快照。"""

        progress = getattr(snapshot, "progress", None)
        title = (getattr(progress, "title", "") or "") if snapshot is not None else ""
        probing = snapshot is not None and snapshot.task_state == "starting" and title == "正在检测设备"
        benching = snapshot is not None and snapshot.task_state == "starting" and title == "正在测试性能"
        busy = snapshot is not None and snapshot.task_state in {"starting", "running", "paused", "stopping"}
        self._set_button_busy(self.probe_button, busy, probing, "检测设备", "检测中…")
        self._set_button_busy(self.bench_button, busy, benching, "性能测试", "测试中…")

    @staticmethod
    def _set_button_busy(button, busy, active, idle_text, busy_text):
        if button.text() != (busy_text if active else idle_text):
            button.setText(busy_text if active else idle_text)
        if button.isEnabled() == bool(busy):
            button.setEnabled(not busy)

    def _add_dictionaries(self):
        try:
            selected, _ = QFileDialog.getOpenFileNames(
                self.window(), "添加密码字典", self._dictionary_start_dir(),
                "字典与压缩包 (*.txt *.lst *.dic *.wordlist *.zip *.7z *.gz);;所有文件 (*.*)")
        except (RuntimeError, OSError) as exc:
            from modules.common_widgets.common_dialogs import MessageDialog
            MessageDialog("添加字典失败", f"文件选择框无法打开：{exc}", self.window()).exec()
            return
        if not selected:
            return
        self._dictionary_dir = str(Path(selected[0]).parent)
        self._append_dictionaries(selected)

    def _dictionary_start_dir(self):
        """回显上次选择目录，目录失效回退系统下载目录。"""
        manager = self.resource_picker.settings_manager
        path = manager.resolve_path(self._dictionary_dir) if self._dictionary_dir else None
        return str(path if path and path.is_dir() else manager.resolve_path("{USER_DOWNLOADS}"))

    def _add_dictionary_folder(self):
        """添加文件夹引用，实际枚举和准备由后台完成。"""
        selected = QFileDialog.getExistingDirectory(self.window(), "添加字典文件夹", self._dictionary_start_dir())
        if selected:
            self._dictionary_dir = selected
            self._append_dictionaries([selected])

    def _append_dictionaries(self, selected):
        """按用户选择顺序添加引用并保存最近目录，不读取文件正文。"""
        existing = {self.dict_list.item(row).data(Qt.UserRole) for row in range(self.dict_list.count())}
        self.dict_list.blockSignals(True)
        try:
            added = 0
            for path in selected:
                if path in existing:
                    continue
                item = QListWidgetItem(Path(path).name, self.dict_list)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked)
                item.setData(Qt.UserRole, path)
                item.setToolTip(path)
                existing.add(path)
                added += 1
        finally:
            self.dict_list.blockSignals(False)
        if added:
            self.settingsChanged.emit()

    def _remove_dictionaries(self):
        for item in reversed(self.dict_list.selectedItems()):
            self.dict_list.takeItem(self.dict_list.row(item))
        self.settingsChanged.emit()

    def _open_dict_menu(self, position):
        from modules.dialog_theme import create_themed_menu, detect_light_theme

        selected = self.dict_list.selectedItems()
        menu = create_themed_menu(self, detect_light_theme(self))
        top_action = menu.addAction("移动到最上面") if len(selected) == 1 else None
        bottom_action = menu.addAction("移动到最下面") if len(selected) == 1 else None
        menu.addSeparator()
        delete_action = menu.addAction(f"删除（{len(selected)}）") if selected else None
        locate_action = menu.addAction("打开文件所在位置") if len(selected) == 1 else None
        chosen = menu.exec(self.dict_list.viewport().mapToGlobal(position))
        if chosen is None:
            return
        if chosen == delete_action:
            self._remove_dictionaries()
        elif chosen == top_action:
            self._move_dictionary(selected[0], 0)
        elif chosen == bottom_action:
            self._move_dictionary(selected[0], self.dict_list.count() - 1)
        elif chosen == locate_action:
            self._locate_dictionary(selected[0])

    def _move_dictionary(self, item, row):
        """把字典条目搬到指定行；勾选与路径原样保留。"""

        current = self.dict_list.row(item)
        if current == row:
            return
        taken = self.dict_list.takeItem(current)
        self.dict_list.insertItem(row, taken)
        self.dict_list.setCurrentItem(taken)
        self.settingsChanged.emit()

    def _locate_dictionary(self, item):
        """用资源管理器定位字典文件（选中状态）；路径失效只提示不崩。"""

        from modules.platform_services.windows_shortcuts import select_file_in_explorer
        from modules.common_widgets.common_dialogs import MessageDialog

        try:
            path = self.resource_picker.settings_manager.resolve_path(str(item.data(Qt.UserRole) or ""))
            select_file_in_explorer(path)
        except (OSError, ValueError) as exc:
            MessageDialog("定位字典失败", str(exc), self.window()).exec()

    def load_settings(self, settings):
        """从标准化配置回显全部控件；路径显示解析后的真实位置。"""

        from PySide6.QtCore import QSignalBlocker

        blockers = [QSignalBlocker(widget) for widget in (
            self, self.compute_group, self.cpu_radio, self.gpu_radio, self.cpu_core_combo,
            self.gpu_combo, self.workload_combo, self.auto_open_dir,
        )]
        data = settings if isinstance(settings, dict) else {}
        self._dictionary_dir = str(data.get("dictionary_dir", "") or "")
        if self.settings_splitter is not None:
            self.settings_splitter.setSizes(data.get("settings_splitter_sizes", [825, 375]))
        try:
            raw_path = str(data.get("hashcat_path", "") or "")
            shown = str(self.resource_picker.settings_manager.resolve_path(raw_path)) if raw_path else ""
        except (OSError, ValueError):
            shown = str(data.get("hashcat_path", "") or "")
        self.hashcat_path.setText(shown)
        self._saved_gpu_device = str(data.get("gpu_device", "") or "")
        if str(data.get("compute_mode", "gpu") or "gpu") == "cpu":
            self.cpu_radio.setChecked(True)
        else:
            self.gpu_radio.setChecked(True)
        self._on_compute_mode_changed_silent()
        threads = data.get("cpu_threads", 0)
        try:
            index = self.cpu_core_combo.findData(max(0, min(int(threads), 64)))
        except (TypeError, ValueError):
            index = 0
        self.cpu_core_combo.setCurrentIndex(index if index >= 0 else 0)
        workload = data.get("workload", 3)
        try:
            self.workload_combo.setCurrentIndex(max(0, min(int(workload) - 1, 3)))
        except (TypeError, ValueError):
            self.workload_combo.setCurrentIndex(2)
        self.mask_edit.setText(str(data.get("mask", "") or ""))
        self.dict_list.blockSignals(True)
        try:
            self.dict_list.clear()
            for entry in (data.get("dictionaries") or []):
                if not isinstance(entry, dict):
                    continue
                path = str(entry.get("path", "") or "")
                if not path:
                    continue
                path = str(self.resource_picker.settings_manager.resolve_path(path))
                item = QListWidgetItem(Path(path).name, self.dict_list)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if entry.get("enabled", True) else Qt.Unchecked)
                item.setData(Qt.UserRole, path)
                item.setToolTip(path)
        finally:
            self.dict_list.blockSignals(False)
        self.output_dir.setText(
            str(self.resource_picker.settings_manager.normalized_output_dir(data.get("output_dir", "")))
        )
        self.auto_open_dir.setChecked(bool(data.get("auto_open_dir", True)))
        self.gpu_combo.setCurrentIndex(-1)
        self._apply_devices(self.service.snapshot.devices)
        self._refresh_compute_enabled()

    def collect_settings(self):
        """返回可落盘的 crack 配置；字典顺序即列表顺序。"""

        from modules.config_manager import make_portable_path

        dictionaries = []
        for row in range(self.dict_list.count()):
            item = self.dict_list.item(row)
            path = str(item.data(Qt.UserRole) or "")
            if path:
                dictionaries.append({"path": make_portable_path(path), "enabled": item.checkState() == Qt.Checked})
        from modules.config_manager import make_portable_path

        raw_path = self.hashcat_path.text().strip()
        portable_path = raw_path if (not raw_path or raw_path.startswith("{")) else make_portable_path(raw_path)
        return {
            "hashcat_path": portable_path,
            "compute_mode": "cpu" if self.cpu_radio.isChecked() else "gpu",
            "gpu_device": str(self.gpu_combo.currentData() or ""),
            "workload": self.workload_combo.currentIndex() + 1,
            "cpu_threads": int(self.cpu_core_combo.currentData() or 0),
            "dictionaries": dictionaries,
            "dictionary_dir": make_portable_path(self._dictionary_dir) if self._dictionary_dir else "",
            "settings_splitter_sizes": self.settings_splitter.sizes() if self.settings_splitter else [825, 375],
            "mask": self.mask_edit.text().strip(),
            "output_dir": self.output_dir.text().strip(),
            "auto_open_dir": self.auto_open_dir.isChecked(),
        }

    def _build_mask_card(self, parent, root):
        card, layout = create_capture_card(
            parent, "自定义掩码",
            "字典都跑完还没出结果时，按你写的格式再拼一轮。比如你知道密码是 8 位数字，"
            "掩码就是 8 个 ?d；完全不知道就留空，只跑字典。",
        )
        self.mask_edit = QLineEdit(card)
        self.mask_edit.setObjectName("captureLineEdit")
        self.mask_edit.setPlaceholderText("如 ?d?d?d?d?d?d?d?d（8 位数字），留空只跑字典")
        self.mask_edit.setToolTip("仅 GPU 支持；CPU 必须留空，否则启动时明确拒绝。")
        layout.addLayout(create_form_row(card, "掩码格式", self.mask_edit, "字典之后追加跑的掩码；留空只跑字典。"))
        cheat = QLabel(
            "?l＝小写字母（a-z，一格一位）\n"
            "?u＝大写字母（A-Z）\n"
            "?d＝数字（0-9，比如生日、电话尾数）\n"
            "?s＝符号（!@# 等）\n"
            "?a＝上面全部混在一起\n"
            "例子：?d?d?d?d?d?d?d?d＝试遍 8 位数字；"
            "?l?l?l?l?d?d＝4 个小写字母加 2 个数字；"
            "位数越长越慢，实际耗时取决于设备和记录；CPU 后端不支持掩码。",
            card,
        )
        cheat.setObjectName("captureDescription")
        cheat.setWordWrap(True)
        layout.addWidget(cheat)
        root.addWidget(card)
        self.mask_edit.editingFinished.connect(lambda: self.settingsChanged.emit())

    def _normalize_output_dir(self):
        try:
            normalized = self.resource_picker.settings_manager.normalized_output_dir(self.output_dir.text())
        except (OSError, ValueError) as exc:
            from modules.common_widgets.common_dialogs import MessageDialog
            MessageDialog("保存目录无效", f"无法使用该目录：{exc}。请选择有效的本地目录。", self).exec()
            return
        self.output_dir.setText(str(normalized))
        self.settingsChanged.emit()
