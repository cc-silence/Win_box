"""常用文件或文件夹条目的编辑弹窗。"""

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFileDialog, QLineEdit, QTextEdit

from modules.config_manager import IMAGES_DIR, resolve_portable_path
from modules.config_services.shortcut_files_manager import ShortcutFileItem
from modules.common_widgets.common_dialogs import MessageDialog
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.settings_pages.dialog_form_helpers import form_row, path_row
from modules.settings_pages.settings_widgets import create_dialog_ok_cancel_buttons, create_hint_label, create_settings_section_title
from modules.shortcut_files.shortcut_file_resource_service import ShortcutFileResourceService


class ShortcutFileDialog(FramelessDialog):
    """编辑一条常用文件或文件夹的 WinBox 显示元数据。

    参数：target_type 是 file 或 folder；item 是待编辑项目，新增时为 None；parent 是设置窗口。
    返回值：点击确定时通过 saved 发送 ShortcutFileItem。
    副作用：只编辑内存；调用方收到 saved 后才写入 shortcut_files.json。
    """

    saved = Signal(object)

    def __init__(self, target_type, item=None, parent=None):
        """创建表单并回显既有条目，不触碰目标资源。"""
        title = "编辑常用文件" if item else ("添加文件夹" if target_type == "folder" else "添加文件")
        super().__init__(title, parent)
        self.target_type = target_type
        self.item = item
        self.setMinimumSize(600, 430)
        self.resize(650, 480)
        self._build_ui()
        if item:
            self._load_item(item)

    def _build_ui(self):
        """创建目标路径、显示名称、图片图标和备注表单。"""
        self.content_layout.setContentsMargins(16, 12, 16, 12)
        self.content_layout.setSpacing(10)
        self.target_edit = QLineEdit(self)
        self.target_button = self._make_path_button("选择")
        self.name_edit = QLineEdit(self)
        self.icon_edit = QLineEdit(self)
        self.icon_button = self._make_path_button("选择")
        self.notes_edit = QTextEdit(self)
        self.notes_edit.setFixedHeight(88)
        self.target_edit.setPlaceholderText("请选择要快速打开的文件" if self.target_type == "file" else "请选择要快速打开的文件夹")
        self.name_edit.setPlaceholderText("仅修改 WinBox 中的显示名称，不修改原始资源")
        self.icon_edit.setPlaceholderText("留空时使用 Windows 原生图标；EXE 会使用其内嵌图标")
        self.notes_edit.setPlaceholderText("可选备注，悬停图标时显示")
        self.target_button.clicked.connect(self._choose_target)
        self.icon_button.clicked.connect(self._choose_icon)
        self.content_layout.addWidget(create_settings_section_title("目标资源", self))
        self.content_layout.addLayout(path_row(self, "目标", self.target_edit, self.target_button))
        self.content_layout.addWidget(create_hint_label("WinBox 只保存路径，不会复制、移动、重命名或修改这个文件或文件夹。", self))
        self.content_layout.addWidget(create_settings_section_title("显示方式", self))
        self.content_layout.addLayout(form_row(self, "显示名称", self.name_edit))
        self.content_layout.addLayout(path_row(self, "显示图标", self.icon_edit, self.icon_button))
        self.content_layout.addLayout(form_row(self, "备注", self.notes_edit))
        ok_button, cancel_button = create_dialog_ok_cancel_buttons(self)
        ok_button.clicked.connect(self._save)
        cancel_button.clicked.connect(self.reject)
        self.button_layout.addWidget(ok_button)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(cancel_button)

    def _make_path_button(self, text):
        """创建统一样式的路径选择按钮。"""
        from modules.settings_pages.settings_widgets import create_settings_button
        return create_settings_button(text, self, "toolbar")

    def _load_item(self, item):
        """回显已有配置，路径令牌转换为用户可读路径。"""
        self.target_edit.setText(str(item.resolve_target_path()))
        self.name_edit.setText(item.name)
        self.icon_edit.setText(str(item.resolve_icon_path()) if item.icon_path else "")
        self.notes_edit.setPlainText(item.notes)

    def _choose_target(self):
        """按条目类型调用文件或文件夹选择器，并填充建议显示名称。"""
        current = resolve_portable_path(self.target_edit.text())
        start = str(current.parent if current.is_file() else current) if current.exists() else str(Path.home())
        if self.target_type == "folder":
            path = QFileDialog.getExistingDirectory(self, "选择常用文件夹", start)
        else:
            path, _ = QFileDialog.getOpenFileName(self, "选择常用文件", start, "所有文件 (*.*)")
        if not path:
            return
        self.target_edit.setText(path)
        if not self.name_edit.text().strip():
            self.name_edit.setText(ShortcutFileResourceService.suggested_name(path))

    def _choose_icon(self):
        """选择 images 目录内的显示图标，避免预设导出引用任意外部图片。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择显示图标", str(IMAGES_DIR / "user_icons"), "图片文件 (*.png *.jpg *.jpeg *.ico *.svg);;所有文件 (*.*)",
        )
        if path:
            self.icon_edit.setText(path)

    def _save(self):
        """校验资源并发送条目；失败时不修改现有配置。"""
        try:
            target_path, actual_type = ShortcutFileResourceService.prepare_target_path(self.target_edit.text(), self.target_type)
            item = ShortcutFileItem(
                name=self.name_edit.text(),
                target_type=actual_type,
                target_path=target_path,
                icon_path=ShortcutFileResourceService.prepare_icon_path(self.icon_edit.text()),
                notes=self.notes_edit.toPlainText(),
                item_id=self.item.id if self.item else None,
            )
        except ValueError as error:
            MessageDialog("无法保存常用文件", str(error), self).exec()
            return
        self.saved.emit(item)
        self.accept()
