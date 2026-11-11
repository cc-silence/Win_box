from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QTextEdit,
)

from modules.update_services.update_settings_manager import UpdateSettingsManager
from modules.download_services.download_paths import validate_download_location
from modules.config_manager import make_portable_path
from modules.common_widgets.combo_box import CommonComboBox as QComboBox
from ..common_widgets.path_list_editor import PathListEditor
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.ui_scale_manager import UiScaleManager
from modules.common_widgets.collapsible_section import CollapsibleSection
from .dialog_form_helpers import (
    create_dialog_path_input,
    form_row,
    path_row,
    set_layout_visible,
)
from .settings_widgets import (
    create_dialog_ok_cancel_buttons,
    create_hint_label,
    create_inline_stack,
    create_settings_scroll_page,
    create_warning_label,
)
from .software_item_constants import UPDATE_STRATEGIES, VERSION_CHECK_METHODS
from .software_item_basic_ui import build_basic_settings_ui, set_basic_settings_tooltips
from .software_item_version_ui import build_version_check_ui
from .software_item_update_actions_ui import build_update_actions_ui
from .software_item_dialog_data import (
    validate_update_config,
    validate_version_check_config,
)
from .software_item_dialog_collector import SoftwareItemDialogConfigCollector
from .software_item_dialog_loader import SoftwareItemDialogValueLoader
from .software_item_dialog_resources import SoftwareItemDialogResourcePicker
from .software_item_dialog_visibility import SoftwareItemDialogVisibilityController

class SoftwareItemDialog(FramelessDialog):
    # 下载项编辑弹窗只负责收集和校验表单数据，复制文件和保存配置交给配置管理器处理。
    def __init__(self, config_manager, item_data=None, parent=None, host_mode=False):
        # config_manager 是 SoftwareItemsConfigManager 实例，用来解析可移植路径和获取脚本目录。
        # item_data 为空表示新建下载项；不为空表示编辑已有下载项。
        super().__init__("更新方案" if host_mode else "下载项编辑", parent)
        self.config_manager = config_manager
        # 主机模式只维护已有软件项的更新方案，不显示或校验联网下载基础字段。
        self.host_mode = bool(host_mode)
        self.update_settings_manager = UpdateSettingsManager()
        self.item_data = dict(item_data or {})
        self.result_data = None
        self.resource_picker = SoftwareItemDialogResourcePicker(self)
        self.value_loader = SoftwareItemDialogValueLoader(self)
        self.visibility_controller = SoftwareItemDialogVisibilityController(self)
        self.config_collector = SoftwareItemDialogConfigCollector(self)

        self.setModal(True)
        self.set_scaled_size((760, 620), (860, 720))
        self._setup_ui()
        self.value_loader.load_values()
        self._connect_signals()

    def _setup_ui(self):
        # 这里创建下载项编辑表单。
        # 所有控件只保存用户正在编辑的临时值，点击“确定”后才写入 result_data。
        self.setObjectName("softwareItemDialog")

        scroll_area, form_frame, form_layout = create_settings_scroll_page(
            self,
            spacing=14,
            margins=(0, 0, 18, 0),
        )
        self.content_layout.addWidget(scroll_area, 1)

        # 错误标签放在滚动区域外部，始终可见
        self.error_label = create_warning_label("", self, hidden=True)
        self.content_layout.addWidget(self.error_label)

        self.name_input = QLineEdit(form_frame)
        self.name_input.setPlaceholderText("例如 7-Zip")
        self.icon_input, self.icon_button = create_dialog_path_input(form_frame, "选择图标")
        self.invert_icon_check = QCheckBox("暗色主题下反转图标颜色", form_frame)
        self.script_input, self.script_button = create_dialog_path_input(form_frame, "选择脚本")
        self.direct_mode_check = QCheckBox("直连", form_frame)
        self.proxy_mode_check = QCheckBox("代理", form_frame)
        self.default_download_mode_combo = QComboBox(form_frame)
        self.default_download_mode_combo.addItem("直连", "direct")
        self.default_download_mode_combo.addItem("代理", "proxy")
        self.default_download_mode_combo.setEnabled(False)
        self.download_mode_switch_notice_check = QCheckBox("切换下载方式前提示", form_frame)
        self.download_mode_switch_notice_input = QTextEdit(form_frame)
        self.download_mode_switch_notice_input.setPlaceholderText("切换下载方式前显示给用户的提示内容")
        self.download_mode_switch_notice_input.setFixedHeight(76)
        self.download_mode_switch_notice_input.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.custom_download_location_check = QCheckBox("自定义下载位置", form_frame)
        self.custom_download_mode_combo = QComboBox(form_frame)
        self.custom_download_mode_combo.addItem("全局下载目录 + 自定义子目录", "subdir")
        self.custom_download_mode_combo.addItem("完全自定义目录", "absolute")
        self.custom_download_path_input, self.custom_download_path_button = create_dialog_path_input(
            form_frame, "选择目录", tooltip="不同软件建议使用各自的目录，避免更新页混淆安装包。"
        )
        self.enabled_check = QCheckBox("启用这个下载项", form_frame)
        self.allow_powershell_check = QCheckBox("允许 BAT 脚本使用 PowerShell 联网", form_frame)
        self.notes_input = QTextEdit(form_frame)
        self.notes_input.setPlaceholderText("可选备注")
        # 基础设置新增下载方式提示后，120px 备注区会显得过矮且容易被内容区挤压。
        # 保持固定舒适高度，较长内容仍由外层滚动区承载，不让窗口布局随输入变化跳动。
        self.notes_input.setFixedHeight(156)
        self.notes_input.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.x64_check = QCheckBox("64位 (x64)", form_frame)
        self.x86_check = QCheckBox("32位 (x86)", form_frame)

        self._set_basic_tooltips()

        self.basic_section = CollapsibleSection("基本设置", expanded=True, parent=form_frame)
        self._setup_basic_ui(self.basic_section)
        if not self.host_mode:
            form_layout.addWidget(self.basic_section)
        else:
            # 主机模式保留基础控件仅供回显旧配置，但不能让未加入布局的子控件覆盖更新方案。
            self.basic_section.hide()

        self.update_section = CollapsibleSection(
            "更新方案",
            # 主机模式只有这一组可编辑内容，首次打开直接展开，避免用户多点一次标题。
            expanded=self.host_mode,
            parent=form_frame,
            animate_initial=not self.host_mode,
        )
        self._setup_update_ui(self.update_section, form_frame)
        form_layout.addWidget(self.update_section)

        self.version_section = CollapsibleSection("当前版本检测方案", expanded=False, parent=form_frame)
        self._setup_version_check_ui(self.version_section, form_frame)
        if not self.host_mode:
            form_layout.addWidget(self.version_section)
        else:
            # 同上：版本检测方案不在主机模式显示，也必须从父容器默认几何位置隐藏。
            self.version_section.hide()

        form_layout.addStretch()

        self.ok_button, self.cancel_button = create_dialog_ok_cancel_buttons(self)
        self.button_layout.addWidget(self.ok_button)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(self.cancel_button)

    def _setup_basic_ui(self, section):
        """委托基础设置区 builder 构建字段布局。"""
        build_basic_settings_ui(self, section)

    def _set_basic_tooltips(self):
        """委托基础设置区 builder 设置字段 tooltip。"""
        set_basic_settings_tooltips(self)

    def _setup_update_ui(self, section, parent):
        # 更新方案只保存“以后怎么更新”的配置，不在这里执行安装、覆盖或重启。
        # 后续真正的更新执行器会读取 software_items.json 里的 update 字段。
        update_hint = create_hint_label(
            "选择下载完成后的处理方式。需要自动安装、覆盖或保留配置时，再开启对应动作。",
            parent,
        )
        section.addWidget(update_hint)

        # 显示位置放在“更新方式”上方，先决定软件显示在哪个更新页标签，再选更新方式。
        self.update_position_list = QListWidget(parent)
        self.update_position_list.setObjectName("settingsListPanel")
        self.update_position_list.setSelectionMode(QListWidget.NoSelection)
        UiScaleManager.for_widget(self).bind_metrics(self.update_position_list, fixed_height=120)
        self.update_position_list.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self.update_position_list))
        # 显示位置由“更新设置”统一管理，下载项编辑只读取并保存 id。
        # 更新方案清单展示全部已启用位置（含主机模式专用），方便多选；
        # 更新页标签仍按主机/普通模式归属显示。
        for item in self.update_settings_manager.all_enabled_positions():
            list_item = QListWidgetItem(item.get("name", item.get("id", "显示位置")))
            list_item.setFlags(list_item.flags() | Qt.ItemIsUserCheckable)
            list_item.setCheckState(Qt.Unchecked)
            list_item.setData(Qt.UserRole, item.get("id", "host"))
            self.update_position_list.addItem(list_item)
        self.update_position_list.setToolTip(
            "选择这个软件以后显示在软件更新页面的哪些标签下。可在设置窗口“更新设置”里自定义显示位置。"
        )
        section.addLayout(form_row(self, "显示位置", self.update_position_list))

        self.update_strategy_combo = QComboBox(parent)
        for strategy_key, strategy in UPDATE_STRATEGIES.items():
            self.update_strategy_combo.addItem(strategy["label"], strategy_key)
        self.update_strategy_combo.setToolTip(
            "选择下载完成后的更新方式。不懂安装流程时建议保持“只下载，不自动安装”。"
        )
        section.addLayout(form_row(self, "更新方式", self.update_strategy_combo))

        # 解压模式紧跟“更新方式”正下方，只对“解压复制”策略生效，显隐由可见性控制器控制。
        self.extract_mode_combo = QComboBox(parent)
        self.extract_mode_combo.addItem("自动去掉最外层文件夹（推荐）", "flatten_top_folder")
        self.extract_mode_combo.addItem("按压缩包原样复制", "keep_structure")
        self.extract_mode_combo.addItem("只复制文件，不要文件夹", "flatten_all_files")
        self.extract_mode_combo.setToolTip(
            "选择压缩包解开后怎么放到目标目录。普通软件通常选推荐项；内核包如果文件藏在多层文件夹里，才选“只复制文件”。"
        )
        self.extract_mode_row = form_row(self, "解压模式", self.extract_mode_combo)
        section.addLayout(self.extract_mode_row)
        self.extract_mode_hint = create_hint_label(
            "推荐项会把 Firefox-setup 这类最外层文件夹去掉，只把里面的程序放进目标目录。"
            "“按压缩包原样复制”会连同最外层文件夹一起复制。"
            "“只复制文件”会把所有子文件夹里的文件直接放到目标目录，适合少数内核包。",
            parent,
        )
        section.addWidget(self.extract_mode_hint)

        self.update_description_label = create_hint_label("", parent)
        section.addWidget(self.update_description_label)

        self.update_warning_label = create_warning_label("", parent)
        section.addWidget(self.update_warning_label)

        self.update_strategy_stack, self.update_stack_pages = create_inline_stack(
            parent,
            UPDATE_STRATEGIES,
        )
        section.addWidget(self.update_strategy_stack)

        self.installer_args_input = QLineEdit(parent)
        self.installer_args_input.setPlaceholderText("例如 /S、/VERYSILENT /NORESTART、/qn")
        self.installer_args_input.setToolTip(
            "安装包静默参数。不同安装包写法不同，不确定时留空，避免安装失败。"
        )
        self.update_stack_pages["run_installer"][1].addLayout(form_row(self, "安装参数", self.installer_args_input))

        installer_args_hint = create_hint_label(
            "安装参数是启动安装包时额外带上的命令，用来控制是否静默安装、是否重启、装到哪里。"
            "不同安装包支持的参数不一样，必须按软件官方说明填写。"
            "例子1：7-Zip 静默安装可填 /S。"
            "例子2：Free Download Manager 指定目录静默安装可填 /DIR=\"{INSTALL_DIR}\" /NORESTART /VERYSILENT。"
            "这里的 {INSTALL_DIR} 会自动替换成下面“安装目录”里填写的路径。不知道参数含义时建议留空。",
            parent,
        )
        self.update_stack_pages["run_installer"][1].addWidget(installer_args_hint)

        self.install_dir_input, self.install_dir_button = create_dialog_path_input(
            parent,
            "选择目录",
            tooltip="安装包最终安装到哪个目录。这个路径会替换安装参数里的 {INSTALL_DIR}，也会传给更新后脚本。",
        )
        self.update_stack_pages["run_installer"][1].addLayout(
            path_row(self, "安装目录", self.install_dir_input, self.install_dir_button)
        )

        self.extract_target_dirs_input = PathListEditor(
            parent,
            mode=PathListEditor.DIRS_ONLY,
            placeholder="一行一个目标目录，例如 C:\\tools\\myapp",
            tooltip="解压后会复制到这些目录。目录不存在时会弹窗询问是否创建。",
            minimum_height=86,
            dir_caption="添加解压复制目标目录",
        )
        self.update_stack_pages["extract_copy"][1].addLayout(
            form_row(self, "目标目录", self.extract_target_dirs_input)
        )

        self.target_dirs_input = PathListEditor(
            parent,
            mode=PathListEditor.FILES_AND_DIRS,
            placeholder="一行一个目标位置，例如 C:\\tools\\ 或 C:\\tools\\tool.exe",
            tooltip="一行一个目标位置。填写目录时保留下载文件原名；填写完整文件路径时会按指定文件名覆盖。",
            minimum_height=70,
            file_caption="添加目标文件",
            dir_caption="添加目标目录",
        )
        self.update_stack_pages["multi_target_copy"][1].addLayout(form_row(self, "目标位置", self.target_dirs_input))

        self.update_script_input, self.update_script_button = create_dialog_path_input(
            parent,
            "选择脚本",
            tooltip=(
                "自定义更新脚本，支持 .py 或 .bat，必须位于 user_scripts 目录内。"
                "脚本会收到下载包、安装目录、目标目录、软件名和可写工作目录共 5 个参数；"
                "完整规则见“脚本开发帮助文档”。"
            ),
        )
        self.update_stack_pages["custom_script"][1].addLayout(
            path_row(self, "更新脚本", self.update_script_input, self.update_script_button)
        )

        self.external_script_input, self.external_script_button = create_dialog_path_input(
            parent, "选择脚本", tooltip="选择自己维护的 BAT、CMD 或 Python 脚本。"
        )
        self.update_stack_pages["external_script"][1].addLayout(
            path_row(self, "外置脚本", self.external_script_input, self.external_script_button)
        )

        self.check_process_check = QCheckBox("更新前检查进程", parent)
        self.check_process_check.setToolTip(
            "更新前检查软件是否正在运行。默认只提示用户关闭，不自动结束进程，避免误杀正在工作的程序。"
        )
        self.process_names_input = QLineEdit(parent)
        self.process_names_input.setPlaceholderText("例如 7zFM.exe; 7zG.exe")
        self.process_names_input.setToolTip("需要检查的进程名，多个用分号分隔。开启进程检查后建议填写。")

        self.backup_enabled_check = QCheckBox("更新前备份配置文件/目录", parent)
        self.backup_enabled_check.setToolTip(
            "让用户自己指定需要保留的配置。程序不会猜测哪些文件是配置，避免误保留或漏保留。"
        )
        self.config_keep_paths_input = PathListEditor(
            parent,
            mode=PathListEditor.FILES_AND_DIRS,
            placeholder="一行一个，例如 config.ini、config\\、data\\settings.json",
            tooltip="填写相对于软件目录的配置文件或文件夹，一行一个。后续更新执行器会按这些路径备份和恢复。",
            minimum_height=82,
            file_caption="添加需要保留的配置文件",
            dir_caption="添加需要保留的配置目录",
        )
        self.pre_delete_enabled_check = QCheckBox("更新前删除指定项", parent)
        self.pre_delete_enabled_check.setToolTip(
            "高风险。开启后会在更新执行前删除下方指定的文件或目录。"
            "适合清理旧缓存、旧插件或旧内核文件；不确定时不要开启。"
        )
        self.pre_delete_paths_input = PathListEditor(
            parent,
            mode=PathListEditor.FILES_AND_DIRS,
            placeholder="一行一个，例如 old.dll、cache\\、C:\\software\\app\\temp.dat",
            tooltip=(
                "更新执行前删除指定文件或目录，一行一个。可以填写绝对路径，"
                "也可以填写相对目标目录的路径。高风险：删除后无法自动恢复，请确认这些文件不需要保留。"
            ),
            minimum_height=70,
            file_caption="添加更新前要删除的文件",
            dir_caption="添加更新前要删除的目录",
        )
        self.post_delete_enabled_check = QCheckBox("更新后删除指定项", parent)
        self.post_delete_enabled_check.setToolTip(
            "开启后会在更新成功后删除下方指定的文件或目录。"
            "适合压缩包里带了当前软件不需要的文件，例如 SSROT 更新后删除 ssr-server.exe。"
        )
        self.post_delete_paths_input = PathListEditor(
            parent,
            mode=PathListEditor.FILES_AND_DIRS,
            placeholder="一行一个，例如 ssr-server.exe、samples\\",
            tooltip=(
                "更新执行后删除指定文件或目录，一行一个。适合压缩包里带了当前软件不需要的文件，"
                "例如 SSROT 更新后删除 ssr-server.exe。"
            ),
            minimum_height=70,
            file_caption="添加更新后要删除的文件",
            dir_caption="添加更新后要删除的目录",
        )

        self.delete_old_dir_check = QCheckBox("解压成功后清空目标目录再复制", parent)
        self.delete_old_dir_check.setToolTip(
            "高风险。压缩包确认解压成功后，先备份需要保留的配置，再清空目标目录并复制新版内容。"
        )
        self.auto_create_dirs_check = QCheckBox("目标目录不存在时自动创建", parent)
        self.auto_create_dirs_check.setToolTip(
            "勾选后，更新时如果目标目录不存在则自动创建，不会弹窗询问。\n"
            "不勾选（默认）则在发现目录不存在时弹窗逐一询问用户是否创建。"
        )
        self.copy_extra_files_check = QCheckBox("更新后复制额外文件", parent)
        self.copy_extra_files_check.setToolTip("高级选项。用于把额外文件复制到指定位置，例如补丁、配置模板或插件。")
        self.extra_copy_rules_input = PathListEditor(
            parent,
            mode=PathListEditor.FILES_WITH_TARGET,
            placeholder="一行一条，例如 C:\\source\\a.dll => plugins\\a.dll",
            tooltip="复制规则格式：源文件路径 => 相对目标目录的路径。点击“添加”按钮选择源文件后，再用文件夹选择器指定目标位置。",
            minimum_height=70,
            file_caption="添加需要复制的源文件",
        )
        self.add_firewall_rules_check = QCheckBox("更新后添加防火墙规则", parent)
        self.add_firewall_rules_check.setToolTip(
            "更新完成后，把指定 exe 加入本地组策略的出站允许规则，可在 gpedit.msc 中查看。\n"
            "规则名称直接显示 EXE 完整路径，并按当前软件条目独立管理。\n"
            "适合本机防火墙默认阻止出站连接的环境；路径无效或创建失败会使本次更新判为失败，但不会回滚已更新程序。"
        )
        self.firewall_rule_paths_input = PathListEditor(
            parent,
            mode=PathListEditor.EXE_ONLY,
            placeholder="一行一个，例如 C:\\software\\app\\app.exe",
            tooltip="选择更新后需要加入 LocalGPO 出站允许规则的 exe 文件。一行一个；规则会持久保留并显示在 gpedit.msc。",
            minimum_height=70,
            file_caption="添加需要放行的 EXE",
        )
        self.firewall_confirm_check = QCheckBox("添加防火墙前需用户确认", parent)
        self.firewall_confirm_check.setToolTip(
            "勾选后，更新执行到添加防火墙步骤前，会先弹窗询问是否真的添加。\n"
            "选择“跳过”则本次更新不添加防火墙，其余更新步骤照常执行。"
        )
        self.firewall_confirm_hint_input = QLineEdit(parent)
        self.firewall_confirm_hint_input.setPlaceholderText("可选，例如：该软件需要联网下载更新，请允许放行")
        self.firewall_confirm_hint_input.setToolTip(
            "自定义提示，会显示在防火墙确认弹窗里。留空时只显示默认提示；填写后会换行追加显示。"
        )

        self.require_admin_check = QCheckBox("使用管理员权限执行更新", parent)
        self.require_admin_check.setToolTip(
            "开启后，后续执行更新时会尝试用管理员权限运行安装包或更新脚本。"
            "适合安装到 Program Files、修改服务或注册表的软件。不确定时建议关闭。"
        )
        self.run_post_script_check = QCheckBox("更新后运行自定义脚本", parent)
        self.run_post_script_check.setToolTip(
            "高级选项。核心更新成功后再运行一个 .py 或 .bat 脚本做收尾处理。"
            "脚本失败会使本次更新失败，完整参数规则见“脚本开发帮助文档”。"
        )
        self.post_script_input, self.post_script_button = create_dialog_path_input(
            parent,
            "选择脚本",
            tooltip=(
                "更新后脚本必须是 .py 或 .bat，并且必须位于 user_scripts 目录内。"
                "临时文件只能写入 WinBox 传入的第 5 个工作目录。"
            ),
        )
        self.restart_exe_input, self.restart_exe_button = create_dialog_path_input(
            parent,
            "选择EXE",
            tooltip="更新完成后，主界面会显示「更新完成重启」按钮，点击后启动这个程序（例如重启软件）。留空则不显示该按钮。",
        )
        self.create_shortcut_check = QCheckBox("创建桌面快捷方式", parent)
        self.create_shortcut_check.setToolTip("勾选后，更新完成时自动在桌面创建下方指定 EXE 的快捷方式。如果快捷方式已存在则跳过，不重复创建。")
        self.shortcut_exe_input, self.shortcut_exe_button = create_dialog_path_input(
            parent,
            "选择EXE",
            tooltip="选择要在桌面创建快捷方式的 EXE 文件。文件可以不在更新目标中，例如选择主程序 exe 即可。",
        )
        self.cleanup_archive_check = QCheckBox("更新后删除下载包", parent)
        self.cleanup_archive_check.setToolTip("更新成功后自动删除下载的压缩包或安装文件。建议开启，避免磁盘堆积。")
        self.verify_signature_check = QCheckBox("更新前验证数字签名", parent)
        self.verify_signature_check.setToolTip(
            "下载完成后先验证文件的 Authenticode 数字签名。适合 exe、msi、msu 等安装文件；压缩包通常没有签名。"
        )
        self.signature_publisher_input = QLineEdit(parent)
        self.signature_publisher_input.setPlaceholderText("可选，例如 Microsoft、Oracle、Mozilla")
        self.signature_publisher_input.setToolTip(
            "可选。填写后还会检查签名证书主题里是否包含该发布者名称。留空只检查签名是否有效。"
        )

        build_update_actions_ui(self, section, parent)

    def _setup_version_check_ui(self, section, parent):
        """委托版本检测区 builder 创建字段和参数页面。"""
        build_version_check_ui(self, section, parent)

    def _connect_signals(self):
        # 只在这里集中连接信号，方便后续排查按钮点击后调用了哪个函数。
        self.icon_button.clicked.connect(self.resource_picker.choose_icon)
        self.script_button.clicked.connect(self.resource_picker.choose_script)
        self.install_dir_button.clicked.connect(
            lambda: self.resource_picker.choose_directory_for(self.install_dir_input, "选择安装目录")
        )
        self.update_script_button.clicked.connect(
            lambda: self.resource_picker.choose_optional_script(self.update_script_input)
        )
        self.external_script_button.clicked.connect(
            lambda: self.resource_picker.choose_external_script(self.external_script_input)
        )
        self.post_script_button.clicked.connect(
            lambda: self.resource_picker.choose_optional_script(self.post_script_input)
        )
        self.restart_exe_button.clicked.connect(self.resource_picker.choose_restart_exe)
        self.shortcut_exe_button.clicked.connect(self.resource_picker.choose_shortcut_exe)
        self.version_file_button.clicked.connect(self.resource_picker.choose_version_file)
        self.version_script_button.clicked.connect(
            lambda: self.resource_picker.choose_version_script(self.version_script_input)
        )
        self.custom_download_location_check.toggled.connect(self._update_custom_download_location)
        self.custom_download_mode_combo.currentIndexChanged.connect(self._update_custom_download_location)
        self.custom_download_path_button.clicked.connect(
            lambda: self.resource_picker.choose_directory_for(self.custom_download_path_input, "选择下载目录")
        )
        self.update_strategy_combo.currentIndexChanged.connect(self.visibility_controller.update_update_inputs)
        self.version_method_combo.currentIndexChanged.connect(self.visibility_controller.update_version_check_inputs)
        self.check_process_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.backup_enabled_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.pre_delete_enabled_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.post_delete_enabled_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.copy_extra_files_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.add_firewall_rules_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.firewall_confirm_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.run_post_script_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.create_shortcut_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.rename_enabled_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.verify_signature_check.toggled.connect(self.visibility_controller.update_update_inputs)
        self.direct_mode_check.toggled.connect(self._update_download_mode_controls)
        self.proxy_mode_check.toggled.connect(self._update_download_mode_controls)
        self.download_mode_switch_notice_check.toggled.connect(self._update_download_mode_controls)
        self.ok_button.clicked.connect(self._accept)
        self.cancel_button.clicked.connect(self.reject)

    def _update_download_mode_controls(self):
        """同步下载方式默认值与切换提示控件状态。

        两种方式都允许时才有默认选择和切换提示的实际意义；只有一种方式时默认值自动
        跟随唯一允许方式，并隐藏提示内容，避免用户误以为固定方式也会发生切换。
        """

        direct_enabled = self.direct_mode_check.isChecked()
        proxy_enabled = self.proxy_mode_check.isChecked()
        both_enabled = direct_enabled and proxy_enabled
        if direct_enabled and not proxy_enabled:
            self.default_download_mode_combo.setCurrentIndex(0)
        elif proxy_enabled and not direct_enabled:
            self.default_download_mode_combo.setCurrentIndex(1)
        self.default_download_mode_combo.setEnabled(both_enabled)
        self.download_mode_switch_notice_check.setEnabled(both_enabled)
        show_notice_input = both_enabled and self.download_mode_switch_notice_check.isChecked()
        set_layout_visible(self.download_mode_notice_row, show_notice_input)

    def _update_custom_download_location(self):
        """按开关和模式同步下载位置控件。"""
        enabled = self.custom_download_location_check.isChecked()
        absolute = self.custom_download_mode_combo.currentData() == "absolute"
        set_layout_visible(self.custom_download_mode_row, enabled)
        set_layout_visible(self.custom_download_path_row, enabled)
        self.custom_download_path_button.setVisible(enabled and absolute)
        self.custom_download_path_input.setPlaceholderText(
            "例如 C:\\Downloads\\Browser" if absolute else "例如 浏览器\\Firefox"
        )

    def _current_default_download_mode(self):
        """返回当前允许方式下有效的默认下载方式。"""

        if self.direct_mode_check.isChecked() and not self.proxy_mode_check.isChecked():
            return "direct"
        if self.proxy_mode_check.isChecked() and not self.direct_mode_check.isChecked():
            return "proxy"
        return self.default_download_mode_combo.currentData() or "direct"

    def _show_error(self, message):
        # 表单错误直接显示在弹窗底部，避免系统 QMessageBox 样式和项目主题不统一。
        self.error_label.setText(message)
        self.error_label.show()

    def _accept(self):
        # 点击“确定”时只做表单校验和临时结果组装。
        # 真正校验资源根目录、写入 JSON 的动作由设置窗口统一处理。
        # 这样“取消”不会产生任何文件副作用。
        self.error_label.hide()
        update_config = self.config_collector.collect_update_config()
        update_error = validate_update_config(update_config, self.config_manager)
        if update_error:
            self._show_error(update_error)
            return
        if self.host_mode:
            # 主机模式禁止新建软件项；编辑时仅覆盖 update 字段，隐藏下载和版本字段原样保留。
            self.result_data = dict(self.item_data)
            self.result_data["type"] = "software"
            self.result_data["id"] = self.item_data.get("id") or uuid4().hex
            self.result_data["update"] = update_config
            self.accept()
            return

        name = self.name_input.text().strip()
        script_path = Path(self.script_input.text().strip())
        if not name:
            self._show_error("请填写软件名称。")
            return
        if not self.direct_mode_check.isChecked() and not self.proxy_mode_check.isChecked():
            self._show_error("下载方式至少要勾选直连或代理中的一项。")
            return
        if not self.x64_check.isChecked() and not self.x86_check.isChecked():
            self._show_error("架构至少要勾选 64 位或 32 位中的一项。")
            return
        if not script_path.exists() or not script_path.is_file():
            self._show_error("获取脚本必须存在。")
            return
        script_type = self.config_manager.script_type_from_path(script_path)
        if not script_type:
            self._show_error("获取脚本必须是 .py 或 .bat 文件。")
            return
        try:
            self.config_manager.prepare_icon_path(self.icon_input.text().strip())
            self.config_manager.prepare_script_path(
                self.script_input.text().strip(),
                "获取下载链接脚本",
                required=True,
            )
        except ValueError as error:
            self._show_error(str(error))
            return
        location = {
            "enabled": self.custom_download_location_check.isChecked(),
            "mode": self.custom_download_mode_combo.currentData(),
            "path": self.custom_download_path_input.text().strip(),
        }
        location_error = validate_download_location(location)
        if location_error:
            self._show_error(location_error)
            return
        if location["enabled"] and location["mode"] == "absolute":
            location["path"] = make_portable_path(self.config_manager.resolve_path(location["path"]))
        version_check_config = self.config_collector.collect_version_check_config()
        version_check_error = validate_version_check_config(version_check_config, self.config_manager)
        if version_check_error:
            self._show_error(version_check_error)
            return

        self.result_data = {
            "type": "software",
            "id": self.item_data.get("id") or uuid4().hex,
            "name": name,
            "icon": self.icon_input.text().strip(),
            "script": self.script_input.text().strip(),
            "script_type": script_type,
            # download_mode 保留为旧调用方兼容字段；download_modes 才描述可选方式、默认值
            # 和切换提示。保存时二者保持同一个默认方式，旧版本读取也不会崩溃。
            "download_mode": self._current_default_download_mode(),
            "download_modes": {
                "direct": self.direct_mode_check.isChecked(),
                "proxy": self.proxy_mode_check.isChecked(),
                "default": self._current_default_download_mode(),
                "switch_notice_enabled": (
                    self.direct_mode_check.isChecked()
                    and self.proxy_mode_check.isChecked()
                    and self.download_mode_switch_notice_check.isChecked()
                ),
                "switch_notice": self.download_mode_switch_notice_input.toPlainText().strip(),
            },
            "download_location": location,
            "enabled": self.enabled_check.isChecked(),
            "allow_powershell_network_for_bat": self.allow_powershell_check.isChecked(),
            "invert_icon_dark_theme": self.invert_icon_check.isChecked(),
            "notes": self.notes_input.toPlainText().strip(),
            "architectures": {
                "x64": self.x64_check.isChecked(),
                "x86": self.x86_check.isChecked(),
            },
            "update": update_config,
            "version_check": version_check_config,
        }
        self.accept()
