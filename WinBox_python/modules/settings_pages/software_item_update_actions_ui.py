"""软件下载项编辑弹窗的更新动作面板构建。

主要作用：把更新前、执行方式、更新后三组动作控件排列到更新动作面板。
输入参数：dialog 是 SoftwareItemDialog 实例；section 是更新方案折叠分组；parent 是字段父控件。
返回值：无。
副作用：创建少量动作专用控件并修改 section 布局，不读写配置、不执行更新。
调用限制：策略参数控件必须已经由 _setup_update_ui 创建完成；配置收集和可见性控制仍由原模块负责。
"""

from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLineEdit, QVBoxLayout

from ..common_widgets.rename_rule_editor import RenameRuleEditor
from .dialog_form_helpers import form_row, path_row, separator, sub_title
from .folder_dialogs import TextInputDialog

def build_update_actions_ui(dialog, section, parent):
    """构建更新动作面板的三组字段。

    参数：dialog 提供已创建的动作控件；section 是更新方案折叠分组；parent 是新控件父对象。
    返回值：无。
    副作用：向 section 添加动作面板，并在 dialog 上保存新增控件属性。
    """
    target_options_row = QHBoxLayout()
    target_options_row.setContentsMargins(0, 0, 0, 0)
    target_options_row.setSpacing(18)
    target_options_row.addWidget(dialog.delete_old_dir_check)
    target_options_row.addWidget(dialog.auto_create_dirs_check)
    target_options_row.addStretch()
    section.addLayout(target_options_row)

    dialog.update_actions_separator = separator(parent)
    section.addWidget(dialog.update_actions_separator)

    dialog.update_actions_frame = QFrame(parent)
    dialog.update_actions_frame.setObjectName("settingsActionPanel")
    dialog.update_actions_layout = QVBoxLayout(dialog.update_actions_frame)
    dialog.update_actions_layout.setContentsMargins(0, 0, 0, 0)
    dialog.update_actions_layout.setSpacing(10)
    section.addWidget(dialog.update_actions_frame)

    layout = dialog.update_actions_layout
    layout.addWidget(sub_title(dialog, "更新前"))
    layout.addWidget(dialog.check_process_check)
    dialog.process_names_row = form_row(dialog, "进程名称", dialog.process_names_input)
    layout.addLayout(dialog.process_names_row)
    layout.addWidget(dialog.backup_enabled_check)
    dialog.config_keep_paths_row = form_row(dialog, "保留配置", dialog.config_keep_paths_input)
    layout.addLayout(dialog.config_keep_paths_row)
    layout.addWidget(dialog.pre_delete_enabled_check)
    dialog.pre_delete_paths_row = form_row(dialog, "更新前删除", dialog.pre_delete_paths_input)
    layout.addLayout(dialog.pre_delete_paths_row)

    layout.addWidget(sub_title(dialog, "执行方式"))
    layout.addWidget(dialog.require_admin_check)
    layout.addWidget(dialog.verify_signature_check)
    dialog.signature_publisher_row = form_row(dialog, "签名发布者", dialog.signature_publisher_input)
    layout.addLayout(dialog.signature_publisher_row)

    layout.addWidget(sub_title(dialog, "更新后"))
    layout.addWidget(dialog.copy_extra_files_check)
    dialog.extra_copy_rules_row = form_row(dialog, "复制规则", dialog.extra_copy_rules_input)
    layout.addLayout(dialog.extra_copy_rules_row)
    layout.addWidget(dialog.post_delete_enabled_check)
    dialog.post_delete_paths_row = form_row(dialog, "更新后删除", dialog.post_delete_paths_input)
    layout.addLayout(dialog.post_delete_paths_row)

    dialog.rename_enabled_check = QCheckBox("更新后重命名文件", parent)
    dialog.rename_enabled_check.setToolTip(
        "勾选后，更新完成时按下方规则对指定文件进行改名。"
        "改名操作在创建快捷方式和防火墙规则之前执行。"
    )
    layout.addWidget(dialog.rename_enabled_check)
    dialog.rename_rule_editor = RenameRuleEditor(parent, text_input_dialog_cls=TextInputDialog)
    dialog.rename_rule_editor.setMinimumHeight(130)
    layout.addWidget(dialog.rename_rule_editor)

    layout.addWidget(dialog.create_shortcut_check)
    dialog.shortcut_row = path_row(
        dialog,
        "快捷方式目标文件",
        dialog.shortcut_exe_input,
        dialog.shortcut_exe_button,
        label_width=108,
    )
    layout.addLayout(dialog.shortcut_row)
    dialog.shortcut_name_input = QLineEdit(parent)
    dialog.shortcut_name_input.setPlaceholderText("留空则使用 EXE 文件名")
    dialog.shortcut_name_input.setToolTip("自定义桌面快捷方式的显示名称。留空时自动使用 EXE 文件名。")
    dialog.shortcut_name_row = form_row(
        dialog,
        "快捷方式名称",
        dialog.shortcut_name_input,
        label_width=88,
    )
    layout.addLayout(dialog.shortcut_name_row)

    # 防火墙相关选项：主开关与“添加前需确认”并排一行，确认提示行紧跟其下。
    dialog.firewall_options_row = QHBoxLayout()
    dialog.firewall_options_row.setContentsMargins(0, 0, 0, 0)
    dialog.firewall_options_row.setSpacing(18)
    dialog.firewall_options_row.addWidget(dialog.add_firewall_rules_check)
    dialog.firewall_options_row.addWidget(dialog.firewall_confirm_check)
    dialog.firewall_options_row.addStretch()
    layout.addLayout(dialog.firewall_options_row)
    dialog.firewall_confirm_hint_row = form_row(
        dialog,
        "防火墙添加提示",
        dialog.firewall_confirm_hint_input,
        label_width=108,
    )
    layout.addLayout(dialog.firewall_confirm_hint_row)
    dialog.firewall_rule_paths_row = form_row(dialog, "防火墙程序", dialog.firewall_rule_paths_input)
    layout.addLayout(dialog.firewall_rule_paths_row)
    layout.addWidget(dialog.run_post_script_check)
    dialog.post_script_row = path_row(dialog, "后置脚本", dialog.post_script_input, dialog.post_script_button)
    layout.addLayout(dialog.post_script_row)
    # “更新后删除下载包”放在后置脚本之后：后置脚本失败时安装包仍保留，便于排查。
    layout.addWidget(dialog.cleanup_archive_check)

    dialog.restart_exe_row = path_row(dialog, "重启程序", dialog.restart_exe_input, dialog.restart_exe_button)
    layout.addLayout(dialog.restart_exe_row)
