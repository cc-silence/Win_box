"""常用命令条目的编辑弹窗。"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
)

from modules.command_services.command_resource_service import COMMAND_SCRIPT_DIR, CommandResourceService
from modules.common_widgets.combo_box import CommonComboBox as QComboBox
from modules.config_manager import BASE_DIR, ConfigManager, IMAGES_DIR, resolve_portable_path
from modules.config_services.command_items_manager import CommandItem
from modules.common_widgets.common_dialogs import MessageDialog
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.settings_pages.dialog_form_helpers import create_dialog_path_input, create_path_button, form_row, path_row
from modules.settings_pages.settings_widgets import (
    create_dialog_ok_cancel_buttons,
    create_hint_label,
    create_separator,
    create_settings_scroll_page,
    create_settings_section_title,
    setup_name_input,
)
from modules.settings_pages.software_item_dialog_data import resolve_text_path


MODE_OPTIONS = (
    ("Windows 系统入口", "shell_open"),
    ("CMD 指令", "cmd"),
    ("PowerShell 指令", "powershell"),
    ("BAT 脚本", "bat"),
    ("HTA 脚本", "hta"),
    ("EXE 文件", "exe"),
)
FILE_MODES = {"bat", "hta", "exe"}


class CommandItemDialog(FramelessDialog):
    """收集并校验一条常用命令的配置数据。

    参数：item 为空时创建新命令，非空时编辑现有命令。
    返回值：通过 saved 信号发送 CommandItem；关闭前不直接写 command_items.json。
    副作用：只修改当前弹窗输入状态，资源校验发生在点击确定时。
    调用限制：系统入口、CMD 和 PowerShell 指令由后续主界面执行器负责启动。
    """

    saved = Signal(object)

    def __init__(self, parent=None, item=None):
        super().__init__("编辑常用命令" if item else "添加常用命令", parent, translucent_background=True)
        self.item = item
        self.config_manager = ConfigManager()
        self._setup_ui()
        if item is not None:
            self._load_item(item)
        else:
            self._update_mode_fields()

    def _setup_ui(self):
        """使用常用设置同款滚动表单和启动选项区构建编辑界面。"""
        self.setMinimumSize(700, 560)
        self.resize(780, 660)
        scroll_area, form_frame, form_layout = create_settings_scroll_page(
            self,
            spacing=10,
            margins=(0, 0, 18, 0),
        )
        self.content_layout.addWidget(scroll_area, 1)

        self.name_edit = QLineEdit(form_frame)
        setup_name_input(self.name_edit)
        self.name_edit.setPlaceholderText("显示在命令窗口按钮上的名称")
        self.name_edit.setToolTip("必填。填写命令窗口按钮显示的名称，例如“本地安全策略”或“清理临时文件”。")
        form_layout.addLayout(form_row(form_frame, "名称", self.name_edit))

        self.icon_edit, self.icon_browse_btn = create_dialog_path_input(
            form_frame, "选择图标", "可选，图标文件路径"
        )
        self.icon_edit.setToolTip("可选。图标必须位于 WinBox 的 images 目录；预设导出时会随包携带图标文件。")
        self.icon_browse_btn.clicked.connect(self._choose_icon)
        form_layout.addLayout(path_row(form_frame, "图标", self.icon_edit, self.icon_browse_btn))

        self.mode_combo = QComboBox(form_frame)
        for label, mode in MODE_OPTIONS:
            self.mode_combo.addItem(label, mode)
        self.mode_combo.setToolTip(
            "选择命令的执行方式。系统入口用于 .msc、.cpl 或 taskmgr；CMD 和 PowerShell 可执行用户输入的指令；"
            "BAT、HTA、EXE 会选择应用目录内的文件。"
        )
        self.mode_combo.currentIndexChanged.connect(self._update_mode_fields)
        form_layout.addLayout(form_row(form_frame, "执行方式", self.mode_combo))

        self.command_edit = QTextEdit(form_frame)
        self.command_edit.setPlaceholderText("例如 gpedit.msc、taskmgr，或 CMD / PowerShell 指令")
        self.command_edit.setFixedHeight(78)
        self.command_edit.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.command_edit.setToolTip("必填。系统入口填写一行命令；CMD 和 PowerShell 可以填写多行指令；文件方式通过右侧按钮选择文件。")
        self.command_browse_btn = create_path_button(form_frame, "选择文件")
        self.command_browse_btn.setToolTip("选择命令条目要启动的 BAT、HTA 或 EXE 文件。")
        self.command_browse_btn.clicked.connect(self._choose_command_file)
        command_row = QHBoxLayout()
        command_row.setContentsMargins(0, 0, 0, 0)
        command_row.setSpacing(8)
        command_row.addWidget(self.command_edit, 1)
        command_row.addWidget(self.command_browse_btn)
        form_layout.addLayout(form_row(form_frame, "命令内容", command_row))

        self.fallback_command_edit = QTextEdit(form_frame)
        self.fallback_command_edit.setPlaceholderText("可选。主命令无法启动时自动尝试，例如 Windows 10 兼容入口")
        self.fallback_command_edit.setFixedHeight(62)
        self.fallback_command_edit.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.fallback_command_edit.setToolTip(
            "可选。仅当主命令无法由 Windows 启动时才尝试备用命令；主命令已启动后不会判断其打开的页面是否符合预期。"
        )
        self.fallback_browse_btn = create_path_button(form_frame, "选择文件")
        self.fallback_browse_btn.setToolTip("选择备用 BAT、HTA 或 EXE 文件。备用文件与主命令使用相同的执行方式。")
        self.fallback_browse_btn.clicked.connect(lambda: self._choose_command_file(self.fallback_command_edit))
        fallback_row = QHBoxLayout()
        fallback_row.setContentsMargins(0, 0, 0, 0)
        fallback_row.setSpacing(8)
        fallback_row.addWidget(self.fallback_command_edit, 1)
        fallback_row.addWidget(self.fallback_browse_btn)
        form_layout.addLayout(form_row(form_frame, "备用命令内容", fallback_row, wrap_label=True))

        self.notes_edit = QTextEdit(form_frame)
        self.notes_edit.setPlaceholderText("可选备注，例如用途、风险或使用注意事项")
        self.notes_edit.setFixedHeight(288)
        self.notes_edit.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.notes_edit.setToolTip("可选。备注会显示为后续主界面命令按钮的鼠标悬停提示。")
        form_layout.addLayout(form_row(form_frame, "备注", self.notes_edit))

        advanced_section = QFrame(form_frame)
        advanced_section.setObjectName("settingsActionPanel")
        advanced_layout = QVBoxLayout(advanced_section)
        advanced_layout.setContentsMargins(0, 4, 0, 0)
        advanced_layout.setSpacing(10)
        advanced_layout.addWidget(create_settings_section_title("启动选项", form_frame))
        advanced_layout.addWidget(create_hint_label("系统入口通常不需要参数或工作目录；自定义 CMD、PowerShell 与脚本命令请确认内容来源可信。", form_frame))

        self.args_edit = QLineEdit(form_frame)
        self.args_edit.setPlaceholderText("可选，系统入口或文件启动参数")
        self.args_edit.setToolTip("可选。系统入口或 BAT/HTA/EXE 的额外参数。CMD 和 PowerShell 指令应直接写在命令内容中。")
        advanced_layout.addLayout(form_row(form_frame, "参数", self.args_edit))

        advanced_layout.addWidget(create_separator(form_frame))
        self.workdir_edit, self.workdir_browse_btn = create_dialog_path_input(
            form_frame, "选择目录", "可选，留空使用默认目录"
        )
        self.workdir_edit.setToolTip("可选。命令或文件启动时的当前目录；留空时由执行器使用默认目录。")
        self.workdir_browse_btn.clicked.connect(self._choose_working_dir)
        advanced_layout.addLayout(path_row(form_frame, "工作目录", self.workdir_edit, self.workdir_browse_btn))

        advanced_layout.addWidget(create_separator(form_frame))
        self.admin_check = QCheckBox("以管理员身份运行", form_frame)
        self.admin_check.setToolTip("开启后后续执行会请求 Windows UAC 真正提权。请只对确认需要管理员权限的命令开启。")
        advanced_layout.addLayout(form_row(form_frame, "权限", self.admin_check))
        advanced_layout.addWidget(create_hint_label("管理员命令会弹出 UAC 确认。CMD 和 PowerShell 可能修改系统设置，请只运行可信内容。", form_frame))
        form_layout.addWidget(advanced_section)

        ok_btn, cancel_btn = create_dialog_ok_cancel_buttons(self)
        ok_btn.clicked.connect(self._on_ok)
        cancel_btn.clicked.connect(self.reject)
        self.button_layout.addWidget(ok_btn)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(cancel_btn)

    def _current_mode(self):
        """返回当前执行方式的数据值。"""
        return str(self.mode_combo.currentData() or "shell_open")

    def _update_mode_fields(self):
        """按执行方式显示文件选择按钮，并调整命令输入提示。"""
        mode = self._current_mode()
        is_file = mode in FILE_MODES
        self.command_browse_btn.setVisible(is_file)
        self.fallback_browse_btn.setVisible(is_file)
        if mode == "shell_open":
            self.command_edit.setPlaceholderText("例如 gpedit.msc、taskmgr、control")
        elif mode == "cmd":
            self.command_edit.setPlaceholderText("例如 ipconfig /flushdns 或多行 CMD 指令")
        elif mode == "powershell":
            self.command_edit.setPlaceholderText("例如 Get-Process | Sort-Object CPU -Descending")
        else:
            self.command_edit.setPlaceholderText("请选择目标文件")
        self.args_edit.setEnabled(mode not in {"cmd", "powershell"})

    def _choose_icon(self):
        """选择 images 目录内的命令图标，不自动复制文件。"""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择图标文件",
            str(IMAGES_DIR / "user_icons"),
            "图片文件 (*.png *.jpg *.jpeg *.ico *.svg);;所有文件 (*.*)",
        )
        if path:
            self.icon_edit.setText(path)

    def _choose_command_file(self, target_edit=None):
        """根据文件执行方式选择受限目录内的 BAT、HTA 或 EXE。

        参数：target_edit 指定接收文件路径的输入框；未传入时写入主命令内容。
        返回值：无。
        副作用：只更新当前弹窗输入框，不复制或移动所选文件。
        """
        mode = self._current_mode()
        if mode == "bat":
            start_dir, file_filter = CommandResourceService.ensure_command_script_dir(), "BAT 脚本 (*.bat);;所有文件 (*.*)"
        elif mode == "hta":
            start_dir, file_filter = CommandResourceService.ensure_command_script_dir(), "HTA 脚本 (*.hta);;所有文件 (*.*)"
        else:
            start_dir, file_filter = BASE_DIR, "程序文件 (*.exe);;所有文件 (*.*)"
        path, _ = QFileDialog.getOpenFileName(self, "选择命令文件", str(start_dir), file_filter)
        if path:
            (target_edit or self.command_edit).setPlainText(path)

    def _choose_working_dir(self):
        """选择命令启动工作目录，不自动创建或修改目录。"""
        path = QFileDialog.getExistingDirectory(self, "选择工作目录", self.workdir_edit.text() or str(BASE_DIR))
        if path:
            self.workdir_edit.setText(path)

    def _load_item(self, item):
        """把现有命令的可移植路径回显为用户可读的真实路径。"""
        self.name_edit.setText(item.name)
        self.icon_edit.setText(resolve_text_path(item.icon_path, self.config_manager))
        command_text = item.command_text
        fallback_command_text = item.fallback_command_text
        if item.command_mode in FILE_MODES:
            command_text = resolve_text_path(command_text, self.config_manager)
            fallback_command_text = resolve_text_path(fallback_command_text, self.config_manager)
        self.command_edit.setPlainText(command_text)
        self.fallback_command_edit.setPlainText(fallback_command_text)
        self.notes_edit.setPlainText(item.notes)
        self.args_edit.setText(item.arguments)
        self.workdir_edit.setText(resolve_text_path(item.working_dir, self.config_manager))
        self.admin_check.setChecked(item.admin_required)
        index = self.mode_combo.findData(item.command_mode)
        self.mode_combo.setCurrentIndex(index if index >= 0 else 0)
        self._update_mode_fields()

    def _on_ok(self):
        """校验输入并发送未保存的 CommandItem 给设置页。"""
        name = self.name_edit.text().strip()
        if not name:
            MessageDialog("无法保存常用命令", "名称不能为空。", self).exec()
            return
        mode = self._current_mode()
        try:
            item = CommandItem(
                name=name,
                command_mode=mode,
                command_text=CommandResourceService.prepare_command_text(self.command_edit.toPlainText(), mode),
                fallback_command_text=CommandResourceService.prepare_optional_command_text(
                    self.fallback_command_edit.toPlainText(), mode
                ),
                icon_path=CommandResourceService.prepare_icon_path(self.icon_edit.text()),
                notes=self.notes_edit.toPlainText().strip(),
                arguments=self.args_edit.text().strip(),
                working_dir=CommandResourceService.prepare_working_dir(self.workdir_edit.text()),
                admin_required=self.admin_check.isChecked(),
                item_id=self.item.id if self.item else None,
                sort_order=self.item.sort_order if self.item else 0,
            )
        except ValueError as error:
            MessageDialog("无法保存常用命令", str(error), self).exec()
            return
        self.saved.emit(item)
        self.accept()
