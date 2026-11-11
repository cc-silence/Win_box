"""下载项编辑窗口表单回显器

主要作用：把已有下载项配置回显到 SoftwareItemDialog 的各个控件中。
它只负责“配置数据 -> 表单控件”的填充，不负责校验、保存或弹窗。

使用方式：SoftwareItemDialog 创建 SoftwareItemDialogValueLoader(self) 实例，
原来的 _load_values 等方法保留为委托，降低主弹窗文件复杂度。
"""

from PySide6.QtCore import Qt

from modules.config_services.software_items_manager import SoftwareItemsConfigManager
from .software_item_dialog_data import lines_to_text, resolve_text_path


class SoftwareItemDialogValueLoader:
    """下载项编辑窗口表单回显器。

    输入参数：dialog 是 SoftwareItemDialog 实例，用来访问 item_data、config_manager
    和各个表单控件。
    副作用：会修改控件显示值，但不会写配置文件。
    """

    def __init__(self, dialog):
        self._dialog = dialog

    def load_values(self):
        """把当前 item_data 回显到所有表单控件。"""
        dialog = self._dialog
        dialog.name_input.setText(dialog.item_data.get("name", ""))
        dialog.icon_input.setText(resolve_text_path(dialog.item_data.get("icon", ""), dialog.config_manager))
        dialog.invert_icon_check.setChecked(bool(dialog.item_data.get("invert_icon_dark_theme", False)))
        dialog.script_input.setText(resolve_text_path(dialog.item_data.get("script", ""), dialog.config_manager))
        self.load_download_modes_values()
        location = dialog.item_data.get("download_location")
        location = location if isinstance(location, dict) else {}
        dialog.custom_download_location_check.setChecked(bool(location.get("enabled", False)))
        location_index = dialog.custom_download_mode_combo.findData(location.get("mode", "subdir"))
        dialog.custom_download_mode_combo.setCurrentIndex(location_index if location_index >= 0 else 0)
        dialog.custom_download_path_input.setText(str(location.get("path", "") or ""))
        dialog._update_custom_download_location()
        dialog.enabled_check.setChecked(bool(dialog.item_data.get("enabled", True)))
        dialog.allow_powershell_check.setChecked(bool(dialog.item_data.get("allow_powershell_network_for_bat", False)))
        dialog.notes_input.setPlainText(dialog.item_data.get("notes", ""))
        self.load_architectures_values()
        self.load_update_values()
        self.load_version_check_values()

    def load_architectures_values(self):
        """回显软件支持的架构；默认下载架构由当前系统自动决定。"""
        dialog = self._dialog
        arch_config = SoftwareItemsConfigManager.normalize_architectures(
            dialog.item_data.get("architectures")
        )
        dialog.x64_check.setChecked(bool(arch_config.get("x64", True)))
        dialog.x86_check.setChecked(bool(arch_config.get("x86", False)))

    def load_download_modes_values(self):
        """回显允许下载方式、默认方式和切换提示。"""

        dialog = self._dialog
        modes = SoftwareItemsConfigManager.normalize_download_modes(
            dialog.item_data.get("download_modes"),
            dialog.item_data.get("download_mode", "direct"),
        )
        dialog.direct_mode_check.setChecked(bool(modes.get("direct", True)))
        dialog.proxy_mode_check.setChecked(bool(modes.get("proxy", False)))
        default_index = dialog.default_download_mode_combo.findData(modes.get("default", "direct"))
        dialog.default_download_mode_combo.setCurrentIndex(default_index if default_index >= 0 else 0)
        dialog.download_mode_switch_notice_check.setChecked(bool(modes.get("switch_notice_enabled", False)))
        dialog.download_mode_switch_notice_input.setPlainText(str(modes.get("switch_notice", "") or ""))
        dialog._update_download_mode_controls()

    def load_update_values(self):
        """回显更新方案配置。"""
        dialog = self._dialog
        update = dialog.config_manager.normalize_update_config(dialog.item_data.get("update", {}))
        index = dialog.update_strategy_combo.findData(update.get("strategy", "download_only"))
        dialog.update_strategy_combo.setCurrentIndex(index if index >= 0 else 0)
        dialog.installer_args_input.setText(update.get("installer_args", ""))
        dialog.install_dir_input.setText(resolve_text_path(update.get("install_dir", ""), dialog.config_manager))
        dialog.target_dirs_input.setPlainText(lines_to_text(update.get("target_dirs", []), dialog.config_manager, resolve_paths=True))
        dialog.extract_target_dirs_input.setPlainText(lines_to_text(update.get("target_dirs", []), dialog.config_manager, resolve_paths=True))
        script_value = resolve_text_path(update.get("update_script", ""), dialog.config_manager)
        dialog.update_script_input.setText(script_value if update.get("strategy") != "external_script" else "")
        dialog.external_script_input.setText(script_value if update.get("strategy") == "external_script" else "")
        position_ids = set(update.get("display_position_ids") or [update.get("display_position_id") or dialog.update_settings_manager.default_position_id()])
        for row in range(dialog.update_position_list.count()):
            item = dialog.update_position_list.item(row)
            item.setCheckState(Qt.Checked if item.data(Qt.UserRole) in position_ids else Qt.Unchecked)
        dialog.check_process_check.setChecked(bool(update.get("check_process", False)))
        dialog.process_names_input.setText(update.get("process_names", ""))
        dialog.backup_enabled_check.setChecked(bool(update.get("backup_enabled", False)))
        dialog.config_keep_paths_input.setPlainText(lines_to_text(update.get("config_keep_paths", []), dialog.config_manager))
        dialog.pre_delete_enabled_check.setChecked(bool(update.get("pre_delete_enabled", False)))
        dialog.pre_delete_paths_input.setPlainText(lines_to_text(update.get("pre_delete_paths", []), dialog.config_manager, resolve_paths=True))
        dialog.post_delete_enabled_check.setChecked(bool(update.get("post_delete_enabled", False)))
        dialog.post_delete_paths_input.setPlainText(lines_to_text(update.get("post_delete_paths", []), dialog.config_manager, resolve_paths=True))
        dialog.delete_old_dir_check.setChecked(bool(update.get("delete_old_dir", False)))
        dialog.auto_create_dirs_check.setChecked(bool(update.get("auto_create_dirs", False)))
        dialog.copy_extra_files_check.setChecked(bool(update.get("copy_extra_files", False)))
        dialog.extra_copy_rules_input.setPlainText(lines_to_text(update.get("extra_copy_rules", []), dialog.config_manager, resolve_paths=True))
        dialog.extra_copy_rules_input.setAutoCreateDirs(update.get("extra_copy_auto_create", True))
        dialog.add_firewall_rules_check.setChecked(bool(update.get("add_firewall_rules", False)))
        dialog.firewall_rule_paths_input.setPlainText(lines_to_text(update.get("firewall_rule_paths", []), dialog.config_manager, resolve_paths=True))
        dialog.firewall_confirm_check.setChecked(bool(update.get("firewall_confirm", False)))
        dialog.firewall_confirm_hint_input.setText(update.get("firewall_confirm_hint", ""))
        extract_index = dialog.extract_mode_combo.findData(update.get("extract_mode", "flatten_top_folder"))
        dialog.extract_mode_combo.setCurrentIndex(extract_index if extract_index >= 0 else 0)
        dialog.require_admin_check.setChecked(bool(update.get("require_admin", False)))
        dialog.run_post_script_check.setChecked(bool(update.get("run_post_script", False)))
        dialog.post_script_input.setText(resolve_text_path(update.get("post_script", ""), dialog.config_manager))
        dialog.restart_exe_input.setText(resolve_text_path(update.get("restart_exe", ""), dialog.config_manager))
        dialog.create_shortcut_check.setChecked(bool(update.get("create_shortcut", False)))
        dialog.shortcut_exe_input.setText(resolve_text_path(update.get("shortcut_exe", ""), dialog.config_manager))
        dialog.shortcut_name_input.setText(update.get("shortcut_name", ""))
        dialog.cleanup_archive_check.setChecked(bool(update.get("cleanup_archive", False)))
        dialog.verify_signature_check.setChecked(bool(update.get("verify_signature", False)))
        dialog.signature_publisher_input.setText(update.get("signature_publisher", ""))
        dialog.rename_enabled_check.setChecked(bool(update.get("rename_enabled", False)))
        dialog.rename_rule_editor.set_rules(update.get("rename_rules", []))
        dialog.visibility_controller.update_update_inputs()

    def load_version_check_values(self):
        """回显当前版本检测方案。"""
        dialog = self._dialog
        version_check = dialog.config_manager.normalize_version_check_config(dialog.item_data.get("version_check", {}))
        index = dialog.version_method_combo.findData(version_check.get("method", "none"))
        dialog.version_method_combo.setCurrentIndex(index if index >= 0 else 0)
        dialog.manual_version_input.setText(version_check.get("manual_version", ""))
        exe_paths = version_check.get("exe_paths", []) or []
        if not exe_paths and version_check.get("exe_path"):
            exe_paths = [version_check.get("exe_path")]
        dialog.version_exe_input.setPlainText(lines_to_text(exe_paths, dialog.config_manager, resolve_paths=True))
        dialog.allow_cli_fallback_check.setChecked(bool(version_check.get("allow_cli_fallback", True)))
        dialog.version_file_input.setText(resolve_text_path(version_check.get("version_file", ""), dialog.config_manager))
        dialog.version_pattern_input.setText(version_check.get("version_pattern", ""))
        dialog.version_script_input.setText(resolve_text_path(version_check.get("version_script", ""), dialog.config_manager))
        dialog.visibility_controller.update_version_check_inputs()
