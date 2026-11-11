"""下载项编辑窗口配置收集器

主要作用：把 SoftwareItemDialog 当前控件值组装成更新方案和版本检测配置字典。
它只做“表单控件 -> 普通 dict/list”的转换，不负责校验资源是否存在，也不写文件。

使用方式：SoftwareItemDialog 创建 SoftwareItemDialogConfigCollector(self) 实例，
原来的 _collect_update_config 等方法保留为委托。
"""

from PySide6.QtCore import Qt

from .software_item_dialog_data import text_to_lines


class SoftwareItemDialogConfigCollector:
    """下载项编辑窗口配置收集器。

    输入参数：dialog 是 SoftwareItemDialog 实例，用于访问各个控件和 config_manager。
    返回值：collect_update_config / collect_version_check_config 返回普通字典。
    副作用：无；不会写配置文件。
    """

    def __init__(self, dialog):
        self._dialog = dialog

    def collect_update_config(self):
        """收集更新方案配置。"""
        dialog = self._dialog
        strategy = dialog.update_strategy_combo.currentData() or "download_only"
        actions_visible = strategy not in {"download_only", "external_script"}
        admin_supported = strategy in {"run_installer", "custom_script"}
        delete_old_supported = strategy in {"extract_copy", "multi_target_copy"}
        selected_targets = self.selected_update_targets()
        return {
            "strategy": strategy,
            "update_targets": selected_targets,
            "display_position_id": selected_targets[0],
            "display_position_ids": selected_targets,
            "installer_args": dialog.installer_args_input.text().strip(),
            "install_dir": dialog.install_dir_input.text().strip(),
            "target_dir": "",
            "target_dirs": self.current_update_target_dirs(),
            "extract_mode": dialog.extract_mode_combo.currentData() or "flatten_top_folder",
            "update_script": (dialog.external_script_input if strategy == "external_script" else dialog.update_script_input).text().strip(),
            "update_script_type": dialog.config_manager.script_type_from_path(dialog.update_script_input.text().strip()),
            "check_process": actions_visible and dialog.check_process_check.isChecked(),
            "process_names": dialog.process_names_input.text().strip(),
            "backup_enabled": actions_visible and dialog.backup_enabled_check.isChecked(),
            "config_keep_paths": text_to_lines(dialog.config_keep_paths_input.toPlainText()),
            "pre_delete_enabled": actions_visible and dialog.pre_delete_enabled_check.isChecked(),
            "pre_delete_paths": text_to_lines(dialog.pre_delete_paths_input.toPlainText()),
            "post_delete_enabled": actions_visible and dialog.post_delete_enabled_check.isChecked(),
            "post_delete_paths": text_to_lines(dialog.post_delete_paths_input.toPlainText()),
            "restore_backup": actions_visible and dialog.backup_enabled_check.isChecked(),
            "delete_old_dir": delete_old_supported and dialog.delete_old_dir_check.isChecked(),
            "auto_create_dirs": delete_old_supported and dialog.auto_create_dirs_check.isChecked(),
            "copy_extra_files": actions_visible and dialog.copy_extra_files_check.isChecked(),
            "extra_copy_rules": text_to_lines(dialog.extra_copy_rules_input.toPlainText()),
            "extra_copy_auto_create": dialog.extra_copy_rules_input.isAutoCreateDirs(),
            "add_firewall_rules": actions_visible and dialog.add_firewall_rules_check.isChecked(),
            "firewall_rule_paths": text_to_lines(dialog.firewall_rule_paths_input.toPlainText()),
            "firewall_confirm": actions_visible and dialog.add_firewall_rules_check.isChecked() and dialog.firewall_confirm_check.isChecked(),
            "firewall_confirm_hint": dialog.firewall_confirm_hint_input.text().strip(),
            "require_admin": admin_supported and dialog.require_admin_check.isChecked(),
            "run_post_script": actions_visible and dialog.run_post_script_check.isChecked(),
            "post_script": dialog.post_script_input.text().strip(),
            "post_script_type": dialog.config_manager.script_type_from_path(dialog.post_script_input.text().strip()),
            "restart_exe": dialog.restart_exe_input.text().strip(),
            "create_shortcut": actions_visible and dialog.create_shortcut_check.isChecked(),
            "shortcut_exe": dialog.shortcut_exe_input.text().strip(),
            "shortcut_name": dialog.shortcut_name_input.text().strip(),
            "cleanup_archive": actions_visible and dialog.cleanup_archive_check.isChecked(),
            "verify_signature": actions_visible and dialog.verify_signature_check.isChecked(),
            "signature_publisher": "",
            "rename_enabled": actions_visible and dialog.rename_enabled_check.isChecked(),
            "rename_rules": dialog.rename_rule_editor.get_rules() if (actions_visible and dialog.rename_enabled_check.isChecked()) else [],
        }

    def selected_update_targets(self):
        """返回用户勾选的更新页显示位置。"""
        dialog = self._dialog
        targets = []
        for row in range(dialog.update_position_list.count()):
            item = dialog.update_position_list.item(row)
            if item.checkState() != Qt.Checked:
                continue
            position_id = item.data(Qt.UserRole)
            if position_id:
                targets.append(position_id)
        return targets or [dialog.update_settings_manager.default_position_id()]

    def current_update_target_dirs(self):
        """按当前更新策略返回对应目标目录列表。"""
        dialog = self._dialog
        strategy = dialog.update_strategy_combo.currentData() or "download_only"
        if strategy == "extract_copy":
            return text_to_lines(dialog.extract_target_dirs_input.toPlainText())
        if strategy == "multi_target_copy":
            return text_to_lines(dialog.target_dirs_input.toPlainText())
        return []

    def collect_version_check_config(self):
        """收集当前版本检测配置。"""
        dialog = self._dialog
        exe_paths = text_to_lines(dialog.version_exe_input.toPlainText())
        method = dialog.version_method_combo.currentData() or "none"
        config = {
            "method": method,
            "manual_version": dialog.manual_version_input.text().strip(),
            "exe_path": exe_paths[0] if exe_paths else "",
            "exe_paths": exe_paths,
            "version_file": dialog.version_file_input.text().strip(),
            "version_pattern": dialog.version_pattern_input.text().strip(),
            "version_script": dialog.version_script_input.text().strip(),
            "version_script_type": dialog.config_manager.script_type_from_path(dialog.version_script_input.text().strip()),
        }
        if method == "exe":
            config["allow_cli_fallback"] = dialog.allow_cli_fallback_check.isChecked()
        return config
