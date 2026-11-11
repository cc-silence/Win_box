"""下载项编辑窗口资源选择器

主要作用：集中管理下载项编辑窗口里的图标、脚本、目录、版本文件等选择对话框，
避免 SoftwareItemDialog 继续堆 QFileDialog 细节。

使用方式：SoftwareItemDialog 创建 SoftwareItemDialogResourcePicker(self) 实例，
原按钮槽函数保留为委托。此模块只把用户选择的路径写回当前表单输入框，
不会保存配置文件。
"""

from PySide6.QtWidgets import QFileDialog


class SoftwareItemDialogResourcePicker:
    """下载项编辑窗口资源选择器。

    输入参数：dialog 是 SoftwareItemDialog 实例，用于访问输入框和 config_manager。
    副作用：用户选择文件或目录后，会修改对应输入框文本。
    """

    def __init__(self, dialog):
        self._dialog = dialog

    def choose_icon(self):
        """选择下载项图标文件。"""
        dialog = self._dialog
        file_path, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择图标文件",
            self.resource_start_dir(dialog.icon_input.text(), dialog.config_manager.default_user_icon_dir()),
            "图片文件 (*.png *.jpg *.jpeg *.ico *.svg);;所有文件 (*.*)",
        )
        if file_path:
            dialog.icon_input.setText(file_path)

    def choose_script(self):
        """选择获取下载链接脚本。"""
        dialog = self._dialog
        file_path, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择获取下载链接脚本",
            self.resource_start_dir(dialog.script_input.text(), dialog.config_manager.default_download_link_python_dir()),
            "获取脚本 (*.py *.bat);;Python 脚本 (*.py);;BAT 脚本 (*.bat)",
        )
        if file_path:
            dialog.script_input.setText(file_path)

    def choose_directory_for(self, line_edit, title):
        """为指定路径输入框选择目录。"""
        directory = QFileDialog.getExistingDirectory(self._dialog, title, line_edit.text())
        if directory:
            line_edit.setText(directory)

    def choose_optional_script(self, line_edit):
        """选择更新脚本或后置脚本。"""
        dialog = self._dialog
        file_path, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择更新脚本",
            self.resource_start_dir(line_edit.text(), dialog.config_manager.update_script_dir()),
            "更新脚本 (*.py *.bat);;Python 脚本 (*.py);;BAT 脚本 (*.bat)",
        )
        if file_path:
            line_edit.setText(file_path)

    def choose_external_script(self, line_edit):
        """选择由用户维护的外置脚本。"""
        dialog = self._dialog
        file_path, _ = QFileDialog.getOpenFileName(
            dialog, "选择外置更新脚本",
            self.resource_start_dir(line_edit.text(), dialog.config_manager.update_script_dir()),
            "脚本 (*.bat *.cmd *.py);;所有文件 (*.*)",
        )
        if file_path:
            line_edit.setText(file_path)

    def choose_restart_exe(self):
        """选择更新后启动的程序。"""
        dialog = self._dialog
        file_path, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择更新后启动的程序",
            dialog.restart_exe_input.text(),
            "程序文件 (*.exe);;所有文件 (*.*)",
        )
        if file_path:
            dialog.restart_exe_input.setText(file_path)

    def choose_shortcut_exe(self):
        """选择用于创建桌面快捷方式的程序。"""
        dialog = self._dialog
        file_path, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择桌面快捷方式目标",
            dialog.shortcut_exe_input.text(),
            "程序文件 (*.exe);;所有文件 (*.*)",
        )
        if file_path:
            dialog.shortcut_exe_input.setText(file_path)

    def choose_version_file(self):
        """选择用于读取当前版本的文本文件。"""
        dialog = self._dialog
        file_path, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择版本文件",
            dialog.version_file_input.text(),
            "文本文件 (*.txt *.json *.ini *.yaml *.yml);;所有文件 (*.*)",
        )
        if file_path:
            dialog.version_file_input.setText(file_path)

    def choose_version_script(self, line_edit):
        """选择当前版本检测脚本。"""
        dialog = self._dialog
        file_path, _ = QFileDialog.getOpenFileName(
            dialog,
            "选择当前版本检测脚本",
            self.resource_start_dir(line_edit.text(), dialog.config_manager.version_check_script_dir()),
            "版本检测脚本 (*.py *.bat);;Python 脚本 (*.py);;BAT 脚本 (*.bat)",
        )
        if file_path:
            line_edit.setText(file_path)

    def resource_start_dir(self, current_text, fallback_dir):
        """返回资源选择对话框的初始目录。"""
        dialog = self._dialog
        text = str(current_text or "").strip()
        if not text:
            return str(fallback_dir)
        current_path = dialog.config_manager.resolve_path(text)
        if current_path.exists():
            return str(current_path.parent if current_path.is_file() else current_path)
        return str(fallback_dir)
