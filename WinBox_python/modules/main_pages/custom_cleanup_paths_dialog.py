"""自定义清理目录编辑弹窗；保存配置与删除文件分离。"""
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHeaderView, QLabel,
                               QLineEdit, QPushButton, QTableWidget, QTableWidgetItem)
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.common_widgets.common_dialogs import apply_common_dialog_theme
from modules.common_widgets.spaced_item_delegate import SpacedItemDelegate, minimum_row_height
from modules.common_widgets.path_drop import local_paths_from_mime
from modules.config_manager import ConfigManager, resolve_portable_path
from modules.dialog_theme import build_base_stylesheet
from .base_page_styles import light_base_page_stylesheet, dark_base_page_stylesheet
from modules.cleanup_services.custom_paths import MAX_PATHS, validate_directory
from modules.ui_scale_manager import UiScaleManager


class CustomCleanupPathsDialog(FramelessDialog):
    """编辑目录与勾选状态；取消不写配置，保存时重新校验，不执行任何清理。"""
    def __init__(self, manager, parent=None):
        super().__init__("自定义清理路径", parent, inherit_parent_stylesheet=False)
        self._apply_page_theme(parent)
        self.manager = manager
        self.saved_entries = None
        self.set_scaled_size((550, 340), (720, 440))
        scale = UiScaleManager.for_widget(self)
        hint = QLabel("勾选的目录及子目录内文件将永久删除，目录本身保留。只添加确定无需保留的缓存目录；保存后需重新扫描。", self)
        hint.setWordWrap(True)
        hint.setObjectName("settingsHint")
        self.content_layout.addWidget(hint)
        self.input = QLineEdit(self)
        self.input.setPlaceholderText("拖入一个或多个缓存文件夹，也可填写或浏览添加")
        self.input.setProperty("winboxPathDrop", False)
        self.input.returnPressed.connect(self.add_input)
        self.content_layout.addWidget(self.input)
        self.table = QTableWidget(0, 1, self)
        self.table.setObjectName("settingsTable")
        self.table.setAlternatingRowColors(True)
        self.table.setHorizontalHeaderLabels(["勾选要清理的文件夹"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(minimum_row_height(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setItemDelegate(SpacedItemDelegate(self.table, show_focus_rect=False))
        self.content_layout.addWidget(self.table, 1)
        self.error = QLabel(self)
        self.error.setObjectName("settingsHint")
        self.error.setWordWrap(True)
        self.content_layout.addWidget(self.error)
        for text, callback in (("添加路径", self.add_input), ("浏览并添加", self.browse),
                               ("删除所选", self.remove_selected), ("取消", self.reject),
                               ("保存", self.accept)):
            button = QPushButton(text, self)
            button.setObjectName("settingsPrimaryButton" if text == "保存" else
                                 "settingsSecondaryButton" if text == "取消" else "settingsToolbarButton")
            scale.bind_metrics(button, min_height=32, min_width=88)
            button.clicked.connect(callback)
            self.button_layout.addWidget(button)
        for target in (self, self.input, self.table, self.table.viewport()):
            target.setAcceptDrops(True)
            target.installEventFilter(self)
        for entry in manager.load():
            self._append(str(resolve_portable_path(entry["path"])), entry["enabled"])

    def _apply_page_theme(self, parent):
        """复用主页面的背景和列表配色，弹窗外壳仍走公共主题。"""
        scale = UiScaleManager.for_widget(self)
        light = getattr(parent, "light_theme", None)
        if light is None:
            apply_common_dialog_theme(self, parent)
            from modules.dialog_theme import detect_light_theme
            light = detect_light_theme(self)
            base = self.styleSheet()
        else:
            base = build_base_stylesheet(ConfigManager(), light,
                                         "light.qss" if light else "dark.qss", scale)
        page = (light_base_page_stylesheet(":/icons/images/icons/cil-arrow-bottom.png", scale)
                if light else dark_base_page_stylesheet(scale))
        page = page.replace("#softwareDownloadPage", "#settingsWindowFrame")
        page = page.replace("#softwareDownloadTable", "#settingsTable")
        page = page.replace("QHeaderView::section", "QTableWidget#settingsTable QHeaderView::section:horizontal")
        self.setStyleSheet(base + "\n" + page)

    def entries(self):
        """返回当前编辑副本，不修改持久配置。"""
        return [{"path": self.table.item(row, 0).text(),
                 "enabled": self.table.item(row, 0).checkState() == Qt.Checked}
                for row in range(self.table.rowCount())]

    def _append(self, path, enabled=True):
        row = self.table.rowCount()
        self.table.insertRow(row)
        item = QTableWidgetItem(path)
        item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
        item.setCheckState(Qt.Checked if enabled else Qt.Unchecked)
        item.setToolTip(path)
        self.table.setItem(row, 0, item)

    def add_paths(self, paths):
        """拖入、浏览和输入共用校验；有效目录追加，不合格项明确提示，不写配置。"""
        errors, added = [], 0
        for value in paths[:MAX_PATHS + 1]:
            try:
                if self.table.rowCount() >= MAX_PATHS:
                    raise ValueError("最多添加 64 个清理目录。")
                path = validate_directory(value, require_exists=True)
                self.manager.normalize(self.entries() + [{"path": str(path), "enabled": True}])
                self._append(str(path))
                added += 1
            except (OSError, ValueError) as exc:
                if len(errors) < 3:
                    errors.append(str(exc))
        self.error.setText("\n".join(errors))
        return added

    def add_input(self):
        """手动添加成功后清空输入框，错误保留原输入。"""
        if self.add_paths([self.input.text()]):
            self.input.clear()

    def eventFilter(self, watched, event):
        """列表和输入框均接收本地目录多选拖放，不接收网络 URL。"""
        if event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
            paths = local_paths_from_mime(event.mimeData())
            if paths:
                if event.type() == QEvent.Drop:
                    self.add_paths(paths)
                event.acceptProposedAction()
                return True
        return super().eventFilter(watched, event)

    def browse(self):
        """复用 Windows 原生目录选择器，选中后仍走同一校验入口。"""
        selected = QFileDialog.getExistingDirectory(self, "选择具体缓存文件夹")
        if selected:
            self.input.setText(selected)
            self.add_input()

    def remove_selected(self):
        """仅移除列表项目，不删除对应文件夹或文件。"""
        for row in sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(row)

    def accept(self):
        """保存勾选状态和目录；失败保持弹窗打开，成功后由页面废弃旧扫描。"""
        try:
            self.saved_entries = self.manager.save(self.entries())
        except (OSError, ValueError) as exc:
            self.error.setText(str(exc))
            return
        super().accept()
