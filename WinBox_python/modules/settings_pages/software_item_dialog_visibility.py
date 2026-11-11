"""下载项编辑窗口控件显示状态管理

主要作用：根据当前更新策略和版本检测方式，控制相关输入框、提示文字、
折叠区内容的显示与启用状态。

使用方式：SoftwareItemDialog 创建 SoftwareItemDialogVisibilityController(self)，
原来的 _update_update_inputs / _update_version_check_inputs 保留为委托。
此模块只修改界面显示状态，不收集配置、不写文件。
"""

from .dialog_form_helpers import set_layout_visible
from .software_item_constants import UPDATE_STRATEGIES, VERSION_CHECK_METHODS


class SoftwareItemDialogVisibilityController:
    """下载项编辑窗口显示状态控制器。

    输入参数：dialog 是 SoftwareItemDialog 实例，用于访问控件和当前选择。
    副作用：会修改控件可见性、启用状态、说明文字和 stacked widget 当前页。
    """

    def __init__(self, dialog):
        self._dialog = dialog

    def update_update_inputs(self):
        """根据当前更新策略刷新更新方案区域。"""
        dialog = self._dialog
        strategy = dialog.update_strategy_combo.currentData() or "download_only"
        actions_visible = strategy not in {"download_only", "external_script"}
        strategy_changed = getattr(dialog, "_active_update_strategy", None) != strategy
        if strategy_changed:
            strategy_info = UPDATE_STRATEGIES.get(strategy, UPDATE_STRATEGIES["download_only"])
            dialog.update_description_label.setText(
                f"{strategy_info['description']}\n适合：{strategy_info['suitable']}"
            )
            dialog.update_warning_label.setText(f"注意：{strategy_info['risk']}")
            dialog.update_strategy_stack.setCurrentWidget(dialog.update_stack_pages[strategy][0])
            dialog.update_strategy_stack.setVisible(strategy != "download_only")
            dialog.update_actions_separator.setVisible(actions_visible)
            dialog.update_actions_frame.setVisible(actions_visible)
            dialog._active_update_strategy = strategy

        is_extract = strategy == "extract_copy"
        admin_supported = strategy in {"run_installer", "custom_script"}
        delete_old_supported = strategy in {"extract_copy", "multi_target_copy"}

        dialog.installer_args_input.setEnabled(strategy == "run_installer")
        dialog.install_dir_input.setEnabled(strategy == "run_installer")
        dialog.install_dir_button.setEnabled(strategy == "run_installer")
        dialog.extract_target_dirs_input.setEnabled(is_extract)
        dialog.target_dirs_input.setEnabled(strategy == "multi_target_copy")
        dialog.update_script_input.setEnabled(strategy == "custom_script")
        dialog.update_script_button.setEnabled(strategy == "custom_script")

        all_visible = actions_visible
        dialog.check_process_check.setVisible(all_visible)
        dialog.backup_enabled_check.setVisible(all_visible)
        dialog.pre_delete_enabled_check.setVisible(all_visible)
        dialog.post_delete_enabled_check.setVisible(all_visible)
        dialog.copy_extra_files_check.setVisible(all_visible)
        dialog.add_firewall_rules_check.setVisible(all_visible)
        dialog.run_post_script_check.setVisible(all_visible)
        dialog.create_shortcut_check.setVisible(all_visible)
        dialog.rename_enabled_check.setVisible(all_visible)
        dialog.cleanup_archive_check.setVisible(all_visible)
        dialog.verify_signature_check.setVisible(all_visible)

        dialog.require_admin_check.setVisible(admin_supported)
        dialog.delete_old_dir_check.setVisible(delete_old_supported)
        dialog.auto_create_dirs_check.setVisible(delete_old_supported)
        dialog.extract_mode_combo.setEnabled(is_extract)
        set_layout_visible(dialog.extract_mode_row, is_extract)
        dialog.extract_mode_hint.setVisible(is_extract)

        process_enabled = dialog.check_process_check.isChecked()
        dialog.process_names_input.setEnabled(process_enabled)
        set_layout_visible(dialog.process_names_row, process_enabled)

        signature_enabled = dialog.verify_signature_check.isChecked()
        dialog.signature_publisher_input.setEnabled(False)
        set_layout_visible(dialog.signature_publisher_row, False)

        backup_enabled = dialog.backup_enabled_check.isChecked()
        dialog.config_keep_paths_input.setEnabled(backup_enabled)
        set_layout_visible(dialog.config_keep_paths_row, backup_enabled)

        pre_delete_enabled = dialog.pre_delete_enabled_check.isChecked()
        dialog.pre_delete_paths_input.setEnabled(pre_delete_enabled)
        set_layout_visible(dialog.pre_delete_paths_row, pre_delete_enabled)

        post_delete_enabled = dialog.post_delete_enabled_check.isChecked()
        dialog.post_delete_paths_input.setEnabled(post_delete_enabled)
        set_layout_visible(dialog.post_delete_paths_row, post_delete_enabled)

        extra_enabled = dialog.copy_extra_files_check.isChecked()
        dialog.extra_copy_rules_input.setEnabled(extra_enabled)
        set_layout_visible(dialog.extra_copy_rules_row, extra_enabled)

        firewall_enabled = actions_visible and dialog.add_firewall_rules_check.isChecked()
        dialog.firewall_confirm_check.setVisible(firewall_enabled)
        dialog.firewall_confirm_check.setEnabled(firewall_enabled)
        dialog.firewall_rule_paths_input.setEnabled(firewall_enabled)
        set_layout_visible(dialog.firewall_rule_paths_row, firewall_enabled)
        firewall_confirm_enabled = firewall_enabled and dialog.firewall_confirm_check.isChecked()
        dialog.firewall_confirm_hint_input.setEnabled(firewall_confirm_enabled)
        set_layout_visible(dialog.firewall_confirm_hint_row, firewall_confirm_enabled)

        post_enabled = dialog.run_post_script_check.isChecked()
        dialog.post_script_input.setEnabled(post_enabled)
        dialog.post_script_button.setEnabled(post_enabled)
        set_layout_visible(dialog.post_script_row, post_enabled)

        shortcut_enabled = actions_visible and dialog.create_shortcut_check.isChecked()
        dialog.shortcut_exe_input.setEnabled(shortcut_enabled)
        dialog.shortcut_exe_button.setEnabled(shortcut_enabled)
        dialog.shortcut_name_input.setEnabled(shortcut_enabled)
        set_layout_visible(dialog.shortcut_row, shortcut_enabled)
        set_layout_visible(dialog.shortcut_name_row, shortcut_enabled)

        rename_enabled = actions_visible and dialog.rename_enabled_check.isChecked()
        dialog.rename_rule_editor.setEnabled(rename_enabled)
        dialog.rename_rule_editor.setVisible(rename_enabled)

        if strategy_changed:
            dialog.update_strategy_stack.adjustSize()
            dialog.update_strategy_stack.updateGeometry()
        dialog.update_section.updateGeometry()

    def update_version_check_inputs(self):
        """根据当前版本检测方式刷新版本检测区域。"""
        dialog = self._dialog
        method = dialog.version_method_combo.currentData() or "none"
        method_info = VERSION_CHECK_METHODS.get(method, VERSION_CHECK_METHODS["none"])
        dialog.version_description_label.setText(
            f"{method_info['description']}\n适合：{method_info['suitable']}"
        )
        dialog.version_notice_label.setText(f"注意：{method_info['notice']}")
        dialog.version_method_stack.setCurrentWidget(dialog.version_stack_pages[method][0])
        dialog.version_method_stack.setVisible(method != "none")
        dialog.allow_cli_fallback_check.setVisible(method == "exe")
        dialog.version_method_stack.adjustSize()
        dialog.version_method_stack.updateGeometry()
        dialog.version_section.updateGeometry()
