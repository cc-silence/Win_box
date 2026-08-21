from PySide6.QtWidgets import QFileDialog

from modules.config_manager import BASE_DIR, IMAGES_DIR, USER_SCRIPTS_DIR, resolve_portable_path


QUICK_SETTINGS_ICON_DIR = IMAGES_DIR / "user_icons"


class QuickSettingsResourcePicker:
    """常用设置编辑弹窗的文件选择器。

    主要作用：统一图标、目标文件和工作目录的默认打开位置。
    输入参数：dialog 是 QuickSettingsEditDialog 实例。
    返回值：用户选择后直接修改对应输入框，不保存配置。
    """

    def __init__(self, dialog):
        self.dialog = dialog

    def choose_icon(self):
        path, _ = QFileDialog.getOpenFileName(
            self.dialog,
            "选择图标文件",
            self._start_dir(self.dialog.icon_edit.text(), QUICK_SETTINGS_ICON_DIR),
            "图片文件 (*.png *.jpg *.jpeg *.ico *.svg);;所有文件 (*.*)",
        )
        if path:
            self.dialog.icon_edit.setText(path)

    def choose_target(self):
        target_type = self.dialog.type_combo.currentData() or self.dialog.type_combo.currentText()
        if target_type in {"BAT 脚本", "bat"}:
            file_filter = "BAT 脚本 (*.bat);;所有文件 (*.*)"
        elif target_type in {"PowerShell 脚本", "ps1"}:
            file_filter = "PowerShell 脚本 (*.ps1);;所有文件 (*.*)"
        elif target_type in {"HTA 脚本", "hta"}:
            file_filter = "HTA 脚本 (*.hta);;所有文件 (*.*)"
        else:
            file_filter = "程序文件 (*.exe);;所有文件 (*.*)"
        fallback_dir = (
            USER_SCRIPTS_DIR / "setting"
            if target_type in {"BAT 脚本", "bat", "PowerShell 脚本", "ps1", "HTA 脚本", "hta"}
            else BASE_DIR
        )
        path, _ = QFileDialog.getOpenFileName(
            self.dialog,
            "选择目标文件",
            self._start_dir(self.dialog.target_edit.text(), fallback_dir),
            file_filter,
        )
        if path:
            self.dialog.target_edit.setText(path)

    def choose_working_dir(self):
        path = QFileDialog.getExistingDirectory(
            self.dialog,
            "选择工作目录",
            self._start_dir(self.dialog.workdir_edit.text(), BASE_DIR),
        )
        if path:
            self.dialog.workdir_edit.setText(path)

    @staticmethod
    def _start_dir(current_text, fallback_dir):
        if not str(current_text or "").strip():
            return str(fallback_dir)
        current = resolve_portable_path(current_text)
        if current.exists():
            return str(current.parent if current.is_file() else current)
        return str(fallback_dir)
