"""跑包设置页：hashcat 路径、设备、档位与保存目录。"""

from pathlib import Path

from PySide6.QtCore import Qt, Signal, QEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListView,
    QStyle,
    QStyleOptionViewItem,
    QTreeWidget,
    QTreeWidgetItem,
    QHeaderView,
    QVBoxLayout,
    QWidget,
)

from modules.common_widgets.spaced_item_delegate import SpacedItemDelegate
from modules.ui_scale_manager import UiScaleManager
from modules.main_pages.page_action_buttons import create_page_icon_button, create_page_text_button
from modules.main_pages.packet_capture.ui_helpers import (
    create_capture_card,
    create_form_row,
    create_path_row,
)
from modules.main_pages.packet_capture.openwrt.resource_picker import OpenWrtResourcePicker
from modules.common_widgets.resizable_list_panel import ResizableListPanel
from modules.common_widgets.combo_box import CommonComboBox as QComboBox
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar


_WORKLOAD_LABELS = ("节能", "标准", "高性能", "极限（可能卡顿）")

# QAbstractItemModel::mimeTypes() 默认返回的内部拖拽格式；QTreeWidget 沿用此格式。
_ITEM_MODEL_MIME = ("application/x-qabstractitemmodeldatalist",)


class AdaptiveGpuCombo(QComboBox):
    """仅扩展显卡弹出列表；每次打开按当前字体和模型重算，收起尺寸不变。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setView(QListView(self))
        self.view().setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.currentTextChanged.connect(self.setToolTip)

    def showPopup(self):
        """测量代理的完整行宽并限制在当前屏幕内，避免快照更新后沿用旧宽度。"""
        view = self.view()
        view.ensurePolished()
        option = QStyleOptionViewItem()
        view.initViewItemOption(option)
        width = 0
        for row in range(self.count()):
            index = self.model().index(row, self.modelColumn(), self.rootModelIndex())
            width = max(width, view.itemDelegate().sizeHint(option, index).width())
        margins = view.contentsMargins()
        width += margins.left() + margins.right()
        width += view.style().pixelMetric(QStyle.PM_ScrollBarExtent, None, view)
        popup = view.window()
        margins = popup.contentsMargins()
        width += margins.left() + margins.right()
        screen = self.screen().availableGeometry()
        width = min(max(self.width(), width), screen.width())
        view.setMinimumWidth(0)
        view.setMaximumWidth(screen.width())
        popup.setMinimumWidth(0)
        popup.setMaximumWidth(screen.width())
        super().showPopup()
        # Qt 原生弹出定位完成后，同步约束窗口，包含右边缘和窄屏场景。
        frame = popup.windowHandle().frameMargins()
        width = min(width, screen.width() - frame.left() - frame.right())
        popup.setFixedWidth(width)
        popup.resize(width, min(popup.height(), screen.height() - frame.top() - frame.bottom()))
        outer = popup.frameGeometry()
        popup.move(max(screen.left(), min(outer.x(), screen.right() - outer.width() + 1)),
                   max(screen.top(), min(outer.y(), screen.bottom() - outer.height() + 1)))


class _LocalDictionaryDrop:
    """两种来源视图共用本地 URL 校验，内部移动交给各自视图。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self, inset_track=True))

    def can_edit(self):
        """默认跟随视图状态；只读表格另行核对页面编辑许可。"""
        return self.isEnabled()

    def _is_internal(self, event):
        """识别 Qt 内部模型拖拽，不依赖 event.source()：真实 Windows 下同一窗口拖拽的 source 可能为空。"""
        return (event.source() in (self, self.viewport())
                or any(event.mimeData().hasFormat(fmt) for fmt in _ITEM_MODEL_MIME))

    def dragEnterEvent(self, event):
        if not self.can_edit():
            event.ignore()
        elif self._is_internal(event):
            super().dragEnterEvent(event)
        elif event.mimeData().hasUrls():
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if not self.can_edit():
            event.ignore()
        elif self._is_internal(event):
            super().dragMoveEvent(event)
        elif event.mimeData().hasUrls():
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def _drop_urls(self, event):
        """处理已通过编辑许可的本地文件/文件夹 URL 导入。"""
        urls = event.mimeData().urls()
        if any(not url.isLocalFile() or url.host() for url in urls):
            from modules.common_widgets.common_dialogs import MessageDialog
            event.ignore()
            MessageDialog("无法添加字典", "拖入内容包含远程 URL，请先下载到本机，再拖入本地文件或文件夹。", self.window()).exec()
        elif self._add_paths([url.toLocalFile() for url in urls]):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        if not self.can_edit():
            event.ignore()
        elif self._is_internal(event):
            # 此列表只接收资源管理器的复制导入；内部拖放不能交给 DropOnly 默认实现，
            # 否则 Qt 会把源行移走而不会在目标列表恢复。
            event.ignore()
        elif event.mimeData().hasUrls():
            self._drop_urls(event)
        else:
            event.ignore()


class DictionaryListWidget(_LocalDictionaryDrop, QListWidget):
    """字典工具使用的单列来源列表，保留其多文件选择和原有布局。"""

    deleteRequested = Signal()

    def __init__(self, parent, add_paths, *, can_edit=None):
        super().__init__(parent)
        self.setItemDelegate(SpacedItemDelegate(self))
        UiScaleManager.for_widget(self).bind_metrics(self, icon_size=18)
        self._add_paths = add_paths
        self._edit_allowed = can_edit

    def can_edit(self):
        if self._edit_allowed is not None:
            return bool(self._edit_allowed())
        return super().can_edit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete and self.can_edit():
            self.deleteRequested.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


def add_source_file_list(parent, layout, add_paths, choose_files, remove_selected, tooltip, clear_all, *,
                         minimum_height=240, can_edit=None):
    """装配工具页共用的来源列表和横排按钮；回调负责各页面的校验与保存。"""
    widget = DictionaryListWidget(parent, add_paths, can_edit=can_edit)
    widget.setObjectName("crackDictionaryList")
    widget.setUniformItemSizes(False)
    widget.setSpacing(4)
    widget.setDragDropMode(QAbstractItemView.DropOnly)
    widget.setDragEnabled(False)
    widget.setDefaultDropAction(Qt.CopyAction)
    widget.setDropIndicatorShown(False)
    widget.setSelectionMode(QAbstractItemView.ExtendedSelection)
    widget.setToolTip(tooltip)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addWidget(ResizableListPanel(widget, parent, minimum_height=minimum_height))
    row = QHBoxLayout()
    add = create_page_text_button(parent, "添加文件", tooltip)
    remove = create_page_text_button(parent, "移除选中", "从列表移除选中的文件，不删除电脑上的原文件。")
    add.clicked.connect(choose_files)
    remove.clicked.connect(remove_selected)
    widget.deleteRequested.connect(remove_selected)
    clear = create_page_text_button(parent, "全部移除", "清空这个列表，不删除电脑上的原文件。")
    clear.setProperty("clearSourceFiles", True)
    clear.clicked.connect(clear_all)
    widget.action_buttons = (add, remove, clear)
    widget.action_layout = row
    row.addWidget(add)
    row.addWidget(remove)
    row.addWidget(clear)
    row.addStretch(1)
    layout.addLayout(row)
    return widget, add, remove


class DictionaryTableWidget(_LocalDictionaryDrop, QTreeWidget):
    """跑包来源的三列平面视图，内部移动整行并保持来源顺序。"""

    orderChanged = Signal()
    deleteRequested = Signal()

    def __init__(self, parent, add_paths, *, can_edit=None):
        super().__init__(parent)
        self.setItemDelegate(SpacedItemDelegate(self))
        UiScaleManager.for_widget(self).bind_metrics(self, icon_size=18)
        self._add_paths = add_paths
        self._edit_allowed = can_edit
        # 拖出列表的放下按复制处理，源行只在列表内部成功重排时才移动；
        # 拖偏到列表外不会删除源行。内部重排仍走下面的 dropEvent 手动换位。
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDropIndicatorShown(True)
        self.setSortingEnabled(False)
        self._sort_column = -1
        self._sort_order = Qt.AscendingOrder
        self.setColumnCount(3)
        self.setHeaderLabels(["字典名称", "大小", "所在位置"])
        self.header().setSectionsClickable(True)
        self.header().sectionClicked.connect(self._sort_by_column)
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setUniformRowHeights(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.header().setSectionResizeMode(0, QHeaderView.Interactive)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.header().setStretchLastSection(True)
        self.setColumnWidth(0, 240)

    def can_edit(self):
        """视图保持可浏览时，修改仍须获得所属页面的即时许可。"""
        return self.isEnabled() and (self._edit_allowed is None or self._edit_allowed())

    def add_source(self, path, enabled=True, *, metadata=None, excluded_paths=()):
        """显示来源元数据，不递归枚举文件夹或读取压缩正文。"""
        from modules.crack_services.dictionary_sources import ARCHIVE_SUFFIXES
        from modules.config_manager import BASE_DIR
        path = Path(path)
        folder, number = False, -1
        try:
            folder = metadata["folder"] if metadata is not None else path.is_dir()
            number = metadata["size"] if metadata is not None else (None if folder else path.stat().st_size)
            size = "文件夹" if folder else f"{number:,} 字节"
            if not folder:
                for unit in ("KiB", "MiB", "GiB", "TiB"):
                    if number < 1024:
                        break
                    number /= 1024
                    size = f"{number:,.1f} {unit}"
        except OSError:
            folder, size = False, "不可用"
        icon = (str(BASE_DIR / "images" / "user_icons" / "icons_software" / "7z.png")
                if path.suffix.lower() in ARCHIVE_SUFFIXES and not folder else
                f":/icons/images/icons/cil-{'folder-open' if folder else 'file'}.png")
        item = QTreeWidgetItem([path.name, size, str(path.parent)])
        item.setFlags((item.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsDropEnabled)
        item.setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)
        item.setData(0, Qt.UserRole, str(path))
        item.setData(0, Qt.UserRole + 1, icon)
        item.setData(0, Qt.UserRole + 2, list(excluded_paths))
        item.setData(0, Qt.UserRole + 3, -1 if folder or number is None else number)
        for column in range(3):
            item.setToolTip(column, str(path))
        self.addTopLevelItem(item)
        from modules.dialog_theme import detect_light_theme
        from modules.icon_utils import get_theme_icon
        item.setIcon(0, get_theme_icon(icon, detect_light_theme(self)))

    def refresh_icons(self):
        """主题变化时复用应用图标着色，不访问磁盘来源。"""
        from modules.dialog_theme import detect_light_theme
        from modules.icon_utils import get_theme_icon
        light = detect_light_theme(self)
        previous = self.blockSignals(True)
        try:
            for row in range(self.topLevelItemCount()):
                item = self.topLevelItem(row)
                item.setIcon(0, get_theme_icon(item.data(0, Qt.UserRole + 1), light))
        finally:
            self.blockSignals(previous)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.StyleChange, QEvent.PaletteChange):
            self.refresh_icons()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete:
            if self.can_edit():
                self.deleteRequested.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

    def startDrag(self, supported_actions):
        """只允许复制语义，避免拖到列表外后 Qt 按移动删除源行；行内重排由 dropEvent 手动完成。"""
        super().startDrag(Qt.CopyAction)

    def dropEvent(self, event):
        if not self.can_edit():
            event.ignore()
        elif self._is_internal(event):
            items = [self.topLevelItem(row) for row in range(self.topLevelItemCount())]
            selected = [item for item in items if item.isSelected()]
            target = self.itemAt(event.position().toPoint())
            destination = self.indexOfTopLevelItem(target) if target else len(items)
            if target and event.position().y() > self.visualItemRect(target).center().y():
                destination += 1
            before = [item for item in items[:destination] if item not in selected]
            after = [item for item in items[destination:] if item not in selected]
            ordered = before + selected + after
            if selected and ordered != items:
                count = self.topLevelItemCount()
                taken = [self.takeTopLevelItem(0) for _ in range(count)]
                try:
                    self.addTopLevelItems(ordered)
                finally:
                    # 换位失败时按原样恢复，行数绝不能减少。
                    if self.topLevelItemCount() != count:
                        while self.topLevelItemCount():
                            self.takeTopLevelItem(0)
                        self.addTopLevelItems(taken if len(taken) == count else items)
                for item in selected:
                    item.setSelected(True)
                self.orderChanged.emit()
            event.setDropAction(Qt.CopyAction)
            event.accept()
        elif event.mimeData().hasUrls():
            self._drop_urls(event)
        else:
            event.ignore()

    def _sort_by_column(self, column):
        """表头点击排序；手动排序，不开自动排序以免与拖动换位打架。"""
        if not self.can_edit() or self.topLevelItemCount() < 2:
            return
        if column == 1:
            # 大小列按字节数排，“10 字节”排在“9 字节”后面。
            descending = column == self._sort_column and self._sort_order == Qt.AscendingOrder
            self.sort_by_size(descending)
            return
        if column == self._sort_column:
            self._sort_order = (Qt.DescendingOrder if self._sort_order == Qt.AscendingOrder
                                else Qt.AscendingOrder)
        else:
            self._sort_column = column
            self._sort_order = Qt.AscendingOrder
        self.sortItems(column, self._sort_order)
        self.header().setSortIndicator(column, self._sort_order)
        self.orderChanged.emit()

    def sort_by_size(self, descending=False):
        """按文件字节数重排，文件夹置顶，同大小按名称；返回是否发生换位。"""
        if self.topLevelItemCount() < 2:
            return False
        self._sort_column = 1
        self._sort_order = Qt.DescendingOrder if descending else Qt.AscendingOrder
        items = [self.topLevelItem(row) for row in range(self.topLevelItemCount())]

        def key(item):
            try:
                size = int(item.data(0, Qt.UserRole + 3))
            except (TypeError, ValueError):
                size = -1
            return (size, str(item.data(0, Qt.UserRole)).casefold())

        folders = [item for item in items if key(item)[0] < 0]
        files = [item for item in items if key(item)[0] >= 0]
        files.sort(key=key, reverse=bool(descending))
        ordered = folders + files
        if ordered == items:
            return False
        while self.topLevelItemCount():
            self.takeTopLevelItem(0)
        self.addTopLevelItems(ordered)
        self.header().setSortIndicator(1, self._sort_order)
        self.orderChanged.emit()
        return True


class CrackSettingsPage(QWidget):
    """跑包纯设置页，无信息窗口。

    参数 service 是跑包常驻服务（探测与基准走后台线程）；settings 是标准化
    crack 配置；页面只收集执行设置，不启动 hashcat。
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

        from modules.desktop_shell.appearance_panel import AppearancePanel
        self.appearance_panel = AppearancePanel(content)
        self._build_hashcat_card(content, root)
        self._build_device_card(content, root)
        self._build_run_card(content, root)
        root.addWidget(self.appearance_panel)
        root.addStretch(1)

        self.load_settings(settings)
        service.devicesChanged.connect(self._apply_devices)
        service.snapshotChanged.connect(self._apply_busy_state)
        self._apply_busy_state(service.snapshot)

    # ---------------- 卡片 ----------------

    def _build_hashcat_card(self, parent, root):
        card, layout = create_capture_card(
            parent, "hashcat 本体",
            "显卡跑包使用此程序，通常无需修改路径。CPU 跑包不需要另装程序。",
        )
        self.hashcat_path = QLineEdit(card)
        self.hashcat_path.setObjectName("captureLineEdit")
        self.hashcat_button = create_page_icon_button(card, ":/icons/images/icons/cil-folder-open.png", "选择 hashcat.exe。")
        layout.addLayout(create_path_row(card, "程序路径", self.hashcat_path, self.hashcat_button, "hashcat.exe 的位置；默认使用跑包工具自带的程序。"))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.probe_button = create_page_text_button(self, "检测设备", "检查当前选择的 CPU 或显卡能否用于跑包。首次使用或更换显卡后，建议先点一次。")
        self.bench_button = create_page_text_button(self, "性能测试", "测试当前设备的大致运算速度，不会处理你的信号。测试期间电脑可能变卡；结果仅供参考，实际跑包速度可能不同。")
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
            "有可用独立显卡时优先选 GPU；没有时可选 CPU 处理小字典，通常会慢一些。",
        )
        self.cpu_radio = QCheckBox("CPU 跑包", card)
        self.cpu_radio.setObjectName("captureCheckBox")
        self.cpu_radio.setToolTip("没有可用显卡或只处理小字典时可选，无需另外安装跑包程序。通常比独立显卡慢，只支持字典；部分包无法处理时会提示改用 GPU。")
        self.cpu_core_combo = QComboBox(card)
        self.cpu_core_combo.setObjectName("captureComboBox")
        self.cpu_core_combo.addItem("自动（全核）", 0)
        for count in range(1, max(1, min(int(_os.cpu_count() or 4), 64)) + 1):
            self.cpu_core_combo.addItem(f"{count} 核", count)
        self.cpu_core_combo.setToolTip("电脑空闲时选“自动（全核）”；还要使用其他软件时，可减少核心数。核心越多通常越快，但电脑可能更卡、发热更多。只影响 CPU 跑包。")
        self.gpu_radio = QCheckBox("GPU 跑包", card)
        self.gpu_radio.setObjectName("captureCheckBox")
        self.gpu_radio.setToolTip("有兼容的独立显卡时优先选择，处理大字典通常更快。先点“检测设备”，再在右侧选择显卡；检测不到时请检查显卡驱动。虚拟显卡通常不能使用。")
        self.gpu_combo = AdaptiveGpuCombo(card)
        self.gpu_combo.setObjectName("captureComboBox")
        self.gpu_combo.setToolTip("一台电脑有多块显卡时选其中一块；自动用第一块。")
        self.use_cuda = QCheckBox("使用CUDA", card)
        self.use_cuda.setObjectName("captureCheckBox")
        self.use_cuda.setToolTip("不清楚就保持关闭，通常也能使用显卡跑包。只有 NVIDIA 显卡且已安装配套 CUDA 软件时才尝试开启；AMD、Intel 显卡不要勾选。部分启动错误会自动尝试原来的方式，CPU 模式不使用此项。")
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
        row.addWidget(self.use_cuda)
        row.addStretch(1)
        layout.addLayout(row)
        root.addWidget(card)
        self.compute_group.buttonToggled.connect(self._on_compute_mode_changed)
        self.cpu_core_combo.currentIndexChanged.connect(lambda _index: self.settingsChanged.emit())
        self.gpu_combo.currentIndexChanged.connect(self._on_gpu_changed)
        self.use_cuda.clicked.connect(self._on_cuda_clicked)

    def _on_cuda_clicked(self, checked):
        """只在用户开启时确认；模态等待和取消期间保持配置关闭，回显不触发。"""
        from PySide6.QtCore import QSignalBlocker
        from modules.common_widgets.common_dialogs import ConfirmDialog
        if checked:
            with QSignalBlocker(self.use_cuda):
                self.use_cuda.setChecked(False)
            dialog = ConfirmDialog("启用 CUDA", "CUDA 仅适用于兼容的 NVIDIA 显卡，AMD/Intel 显卡请使用 OpenCL。\n\n"
                "必须安装与显卡和 Hashcat 兼容的 NVIDIA 驱动、CUDA Toolkit 及 NVRTC 运行库；缺失或版本不匹配会导致运行报错。", self.window(), yes_text="启用 CUDA")
            accepted = dialog.exec() == dialog.Accepted
            dialog.deleteLater()
            if not accepted or self.service.is_busy:
                self.settingsChanged.emit()
                return
            with QSignalBlocker(self.use_cuda):
                self.use_cuda.setChecked(True)
        self._saved_gpu_device = self._saved_gpu_identity = self._saved_gpu_backend = ""
        with QSignalBlocker(self.gpu_combo):
            self.gpu_combo.setCurrentIndex(-1)
        self._apply_devices(())

    def _on_gpu_changed(self, _index):
        """保存编号的同时保存物理身份和枚举后端，自动选择清掉旧绑定。"""
        self._saved_gpu_device = str(self.gpu_combo.currentData() or "")
        self._saved_gpu_identity = str(self.gpu_combo.currentData(Qt.UserRole + 1) or "")
        self._saved_gpu_backend = str(self.gpu_combo.currentData(Qt.UserRole + 2) or "")
        self.settingsChanged.emit()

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
        self.use_cuda.setEnabled(not cpu and not self.service.is_busy)
        if hasattr(self, "gpu_dictionary_batch"):
            self.gpu_dictionary_batch.setEnabled(not cpu)

    def _build_run_card(self, parent, root):
        card, layout = create_capture_card(parent, "跑包策略", "较高档位通常更快，也更占用电脑；还要使用其他软件时可调低。")
        self.workload_combo = QComboBox(card)
        self.workload_combo.setObjectName("captureComboBox")
        self.workload_combo.addItems(_WORKLOAD_LABELS)
        layout.addLayout(create_form_row(card, "GPU 性能档位", self.workload_combo,
            "只影响 GPU 跑包。还要使用电脑时选较低档位；电脑空闲、散热良好时可选较高档位，通常更快，但可能让电脑变卡、发热增加。CPU 模式请调整核心数。"))
        self.output_dir = QLineEdit(card)
        self.gpu_dictionary_batch = QCheckBox("GPU 按字典批量跑包", card)
        self.gpu_dictionary_batch.setObjectName("captureCheckBox")
        self.gpu_dictionary_batch.setToolTip("仅用于 GPU：按预设、字典顺序，一次处理多个未完成信号，减少重复初始化。关闭时沿用原顺序；运行中修改从下次开始生效。")
        layout.addWidget(self.gpu_dictionary_batch)
        self.gpu_dictionary_batch.toggled.connect(lambda _checked: self.settingsChanged.emit())
        self.output_dir.setObjectName("captureLineEdit")
        self.output_dir_button = create_page_icon_button(card, ":/icons/images/icons/cil-folder-open.png", "选择跑包结果目录。")
        layout.addLayout(create_path_row(card, "保存目录", self.output_dir, self.output_dir_button, "选择基础目录后会自动使用其下的“跑包”文件夹。"))
        self.auto_open_dir = QCheckBox("跑出密码后打开结果目录", card)
        self.auto_open_dir.setObjectName("captureCheckBox")
        self.auto_open_dir.setToolTip("跑出密码才弹目录；没跑出不打扰。")
        layout.addWidget(self.auto_open_dir)
        self.notify_on_cracked = QCheckBox("跑出密码后弹窗通知", card)
        self.notify_on_cracked.setObjectName("captureCheckBox")
        self.notify_on_cracked.setToolTip("取消勾选后不弹出密码及成功结果通知；密码、结果文件和跑包记录仍正常保存。打开结果目录由上面的选项独立控制。")
        layout.addWidget(self.notify_on_cracked)
        root.addWidget(card)
        self.workload_combo.currentIndexChanged.connect(lambda _index: self.settingsChanged.emit())
        self.output_dir.editingFinished.connect(self._normalize_output_dir)
        self.output_dir_button.clicked.connect(self._choose_output_dir)
        self.auto_open_dir.toggled.connect(lambda _checked: self.settingsChanged.emit())
        self.notify_on_cracked.toggled.connect(lambda _checked: self.settingsChanged.emit())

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

        from modules.crack_services.gpu_backend import physical_device_key
        requested = "cuda" if self.use_cuda.isChecked() else "opencl"
        snapshot = self.service.snapshot
        if (getattr(snapshot, "gpu_requested_cuda", False) == self.use_cuda.isChecked()
                and devices and all(d.backend.lower() == "opencl" for d in devices)):
            requested = "opencl"
        gpus = [item for item in (devices or ()) if item.kind == "gpu" and item.backend.lower() == requested]
        saved = getattr(self, "_saved_gpu_device", "")
        identity = getattr(self, "_saved_gpu_identity", "")
        backend = getattr(self, "_saved_gpu_backend", "")
        self.gpu_combo.blockSignals(True)
        try:
            self.gpu_combo.clear()
            self.gpu_combo.addItem("自动（第一块）", "")
            for device in gpus:
                self.gpu_combo.addItem(f"{device.name}（{device.backend or 'GPU'}）", device.device_id)
                row = self.gpu_combo.count() - 1
                self.gpu_combo.setItemData(row, physical_device_key(device), Qt.UserRole + 1)
                self.gpu_combo.setItemData(row, device.backend.lower(), Qt.UserRole + 2)
            matches = [row for row in range(1, self.gpu_combo.count())
                       if identity and self.gpu_combo.itemData(row, Qt.UserRole + 1) == identity]
            if len(matches) == 1:
                self.gpu_combo.setCurrentIndex(matches[0])
            elif saved:
                self.gpu_combo.addItem(f"设备 {saved}（待检测）", saved)
                row = self.gpu_combo.count() - 1
                self.gpu_combo.setItemData(row, identity, Qt.UserRole + 1)
                self.gpu_combo.setItemData(row, backend, Qt.UserRole + 2)
                self.gpu_combo.setCurrentIndex(row)
        finally:
            self.gpu_combo.blockSignals(False)
        for row in range(self.gpu_combo.count()):
            self.gpu_combo.setItemData(row, self.gpu_combo.itemText(row), Qt.ToolTipRole)
        self.gpu_combo.setToolTip("有多块显卡时，优先选性能较好的独立显卡；不确定可选“自动（第一块）”。列表不全时点“检测设备”。\n当前选择：" + self.gpu_combo.currentText())
        self._on_gpu_changed(self.gpu_combo.currentIndex())

    def _apply_busy_state(self, snapshot):
        """按后台状态锁定检测/基准按钮并改字，结束自动恢复；只读快照。"""

        progress = getattr(snapshot, "progress", None)
        title = (getattr(progress, "title", "") or "") if snapshot is not None else ""
        probing = snapshot is not None and snapshot.task_state == "starting" and title == "正在检测设备"
        benching = snapshot is not None and snapshot.task_state == "starting" and title == "正在测试性能"
        busy = snapshot is not None and snapshot.task_state in {"starting", "running", "paused", "stopping"}
        self._set_button_busy(self.probe_button, busy, probing, "检测设备", "检测中…")
        self._set_button_busy(self.bench_button, busy, benching, "性能测试", "测试中…")
        self.use_cuda.setEnabled(not busy and self.gpu_radio.isChecked())

    @staticmethod
    def _set_button_busy(button, busy, active, idle_text, busy_text):
        if button.text() != (busy_text if active else idle_text):
            button.setText(busy_text if active else idle_text)
        if button.isEnabled() == bool(busy):
            button.setEnabled(not busy)

    def load_settings(self, settings):
        """从标准化配置回显全部控件；路径显示解析后的真实位置。"""

        from PySide6.QtCore import QSignalBlocker

        blockers = [QSignalBlocker(widget) for widget in (
            self, self.compute_group, self.cpu_radio, self.gpu_radio, self.cpu_core_combo,
            self.gpu_combo, self.workload_combo, self.auto_open_dir, self.notify_on_cracked, self.use_cuda,
            self.gpu_dictionary_batch,
        )]
        data = settings if isinstance(settings, dict) else {}
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        data = dict(data, **CaptureSettingsManager.normalize_gpu_settings(data))
        self.use_cuda.setChecked(data["use_cuda"])
        self.gpu_dictionary_batch.setChecked(CaptureSettingsManager._bool(
            data.get("gpu_dictionary_batch"), CaptureSettingsManager.DEFAULTS["crack"]["gpu_dictionary_batch"]))
        if self.settings_splitter is not None:
            self.settings_splitter.setSizes(data.get("settings_splitter_sizes", [825, 375]))
        try:
            raw_path = str(data.get("hashcat_path", "") or "")
            shown = str(self.resource_picker.settings_manager.resolve_path(raw_path)) if raw_path else ""
        except (OSError, ValueError):
            shown = str(data.get("hashcat_path", "") or "")
        self.hashcat_path.setText(shown)
        self._saved_gpu_device = str(data.get("gpu_device", "") or "")
        self._saved_gpu_identity = data["gpu_identity"]
        self._saved_gpu_backend = data["gpu_backend"]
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
        self.output_dir.setText(
            str(self.resource_picker.settings_manager.normalized_crack_output_dir(data.get("output_dir", "")))
        )
        self.auto_open_dir.setChecked(bool(data.get("auto_open_dir", True)))
        self.notify_on_cracked.setChecked(CaptureSettingsManager._bool(data.get("notify_on_cracked"), True))
        self.gpu_combo.setCurrentIndex(-1)
        self._apply_devices(self.service.snapshot.devices)
        self._refresh_compute_enabled()

    def collect_settings(self):
        """返回可落盘的 crack 配置；字典顺序即列表顺序。"""

        from modules.config_manager import make_portable_path

        raw_path = self.hashcat_path.text().strip()
        portable_path = raw_path if (not raw_path or raw_path.startswith("{")) else make_portable_path(raw_path)
        return {
            "hashcat_path": portable_path,
            "compute_mode": "cpu" if self.cpu_radio.isChecked() else "gpu",
            "gpu_device": str(self.gpu_combo.currentData() or ""),
            "use_cuda": self.use_cuda.isChecked(),
            "gpu_identity": str(self.gpu_combo.currentData(Qt.UserRole + 1) or ""),
            "gpu_backend": str(self.gpu_combo.currentData(Qt.UserRole + 2) or ""),
            "workload": self.workload_combo.currentIndex() + 1,
            "gpu_dictionary_batch": self.gpu_dictionary_batch.isChecked(),
            "cpu_threads": int(self.cpu_core_combo.currentData() or 0),
            "settings_splitter_sizes": self.settings_splitter.sizes() if self.settings_splitter else [825, 375],
            "output_dir": self.resource_picker.settings_manager.portable_crack_output_dir(self.output_dir.text()),
            "auto_open_dir": self.auto_open_dir.isChecked(),
            "notify_on_cracked": self.notify_on_cracked.isChecked(),
        }

    def _normalize_output_dir(self):
        try:
            normalized = self.resource_picker.settings_manager.normalized_crack_output_dir(self.output_dir.text())
        except (OSError, ValueError) as exc:
            from modules.common_widgets.common_dialogs import MessageDialog
            MessageDialog("保存目录无效", f"无法使用该目录：{exc}。请选择有效的本地目录。", self).exec()
            return
        self.output_dir.setText(str(normalized))
        self.settingsChanged.emit()

    def _choose_output_dir(self):
        """跑包目录选择与手动输入走同一规则，取消不保存。"""
        selected = QFileDialog.getExistingDirectory(self.window(), "选择跑包结果目录", self.output_dir.text())
        if selected:
            self.output_dir.setText(selected)
            self._normalize_output_dir()
