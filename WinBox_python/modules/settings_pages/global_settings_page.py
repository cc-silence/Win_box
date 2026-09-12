from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QKeySequenceEdit,
    QPushButton,
    QVBoxLayout,
)

from modules.common_widgets.combo_box import CommonComboBox as QComboBox
from .settings_widgets import (
    create_hint_label,
    create_scale_control_row,
    create_separator,
    create_settings_button,
    create_settings_scroll_page,
    create_settings_section_title,
)


def build_global_page(window):
    """创建设置窗口里的"全局设置"页面。

    主要作用：编辑界面缩放、字体、字体尺寸、快捷命令热键、常驻行为、开机启动、
    内存优化、关闭按钮行为；提供配置导入导出、更新说明和桌面快捷方式入口。
    输入参数：window 是 SettingsWindow，提供缩放管理器、配置对象和后续保存时需要读取的控件引用。
    返回值：BounceScrollArea 页面控件。
    副作用：会把控件挂到 window 上，便于 SettingsWindow 加载、预览和保存；不直接写配置文件。
    """

    page, container, layout = create_settings_scroll_page(window.pages)

    # 主题切换入口已经移动到主窗口灯泡按钮。
    # 这里保留隐藏的 QComboBox，继续复用设置窗口原有的加载、保存和主题预览逻辑。
    window.theme_combo = QComboBox(container)
    window._setup_theme_combo(False)
    window.theme_combo.hide()

    # ── 界面外观 ──────────────────────────────────────────────
    layout.addWidget(create_settings_section_title("界面外观", container))

    scale_controls = create_scale_control_row(
        container,
        window.scale_manager,
        "界面缩放",
        80,
        150,
        10,
        10,
        10,
        "%",
        "调整整个 WinBox 的界面缩放，只影响本软件，不修改 Windows 系统缩放。推荐保持 100%。",
        "和左侧滑杆相同，用数字方式设置界面缩放百分比。",
    )
    window.ui_scale_slider = scale_controls["slider"]
    window.ui_scale_value_label = scale_controls["spin_box"]
    window.ui_scale_suffix_label = scale_controls["suffix_label"]
    layout.addLayout(scale_controls["layout"])

    font_row = QHBoxLayout()
    font_row.setContentsMargins(0, 0, 0, 0)
    font_row.setSpacing(window.scale_manager.px(10))
    font_label = QLabel("界面字体", container)
    font_label.setMinimumWidth(window.scale_manager.px(86))
    font_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    window.ui_font_combo = QComboBox(container)
    window.ui_font_combo.addItem("默认字体 (微软雅黑)", "default")
    window.ui_font_combo.addItem("微软雅黑（粗体）", "bold")
    window.ui_font_combo.addItem("宋体", "SimSun")
    window.ui_font_combo.addItem("黑体", "SimHei")
    window.ui_font_combo.addItem("微软雅黑", "Microsoft YaHei")
    window.ui_font_combo.addItem("楷体", "KaiTi")
    window.ui_font_combo.addItem("仿宋", "FangSong")
    window.ui_font_combo.addItem("Arial", "Arial")
    window.ui_font_combo.addItem("Consolas", "Consolas")
    window.ui_font_combo.setToolTip("更改 WinBox 界面的字体样式。粗体适合近视用户。")
    font_row.addWidget(font_label)
    font_row.addWidget(window.ui_font_combo, 1)
    layout.addLayout(font_row)

    font_size_controls = create_scale_control_row(
        container,
        window.scale_manager,
        "字体尺寸",
        8,
        18,
        1,
        1,
        1,
        "pt",
        "调整 WinBox 界面文字大小。这个设置会影响主窗口按钮文字和鼠标悬停提示。",
        "用数字方式设置界面字体尺寸，单位是 pt。",
        unit_width=24,
    )
    window.ui_font_size_slider = font_size_controls["slider"]
    window.ui_font_size_value_label = font_size_controls["spin_box"]
    window.ui_font_size_suffix_label = font_size_controls["suffix_label"]
    layout.addLayout(font_size_controls["layout"])

    # ── 行为设置 ──────────────────────────────────────────────
    layout.addWidget(create_separator(container))
    layout.addWidget(create_settings_section_title("行为设置", container))

    hotkey_row = QHBoxLayout()
    hotkey_row.setContentsMargins(0, 0, 0, 0)
    hotkey_row.setSpacing(window.scale_manager.px(10))
    window.launcher_hotkey_enabled = QCheckBox(container)
    window.launcher_hotkey_enabled.setToolTip("勾选后启用快捷命令弹窗快捷键；取消勾选则关闭该快捷键，不再系统级拦截按键。")
    window.launcher_hotkey_enabled.toggled.connect(lambda checked: window.launcher_hotkey_edit.setEnabled(checked))
    hotkey_label = QLabel("快捷命令弹窗快捷键", container)
    hotkey_label.setMinimumWidth(window.scale_manager.px(86))
    hotkey_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    window.launcher_hotkey_edit = QKeySequenceEdit(container)
    window.launcher_hotkey_edit.setToolTip(
        "按下需要的单组快捷键后点击确定保存。默认 Alt+Shift+F；如果被其他软件占用，会自动改用备用快捷键。\n"
        "注意：不要使用 Shift+F 等简单组合，因为 RegisterHotKey 会系统级拦截该按键，导致所有程序中无法输入大写字母。"
    )
    hotkey_row.addWidget(window.launcher_hotkey_enabled)
    hotkey_row.addWidget(hotkey_label)
    hotkey_row.addWidget(window.launcher_hotkey_edit, 1)
    layout.addLayout(hotkey_row)
    layout.addWidget(create_hint_label("按该快捷键显示或隐藏置顶快捷命令弹窗。Esc 或点击弹窗外侧也会隐藏弹窗。建议使用含 Alt 的组合键，避免拦截正常输入。", container))

    window.launcher_resident_enabled = QCheckBox("快捷命令常驻", container)
    window.launcher_resident_enabled.setToolTip("开启后主窗口隐藏到托盘时仍保留快捷命令热键；关闭后不注册此热键。")
    layout.addWidget(window.launcher_resident_enabled)
    window.run_at_login_enabled = QCheckBox("开机后在后台启动 WinBox", container)
    window.run_at_login_enabled.setToolTip("Windows 登录时只启动已开启的常驻功能，不创建主窗口。全部常驻功能关闭时会自动移除启动项。")
    layout.addWidget(window.run_at_login_enabled)

    window.auto_optimize_memory_enabled = QCheckBox("自动优化内存", container)
    window.auto_optimize_memory_enabled.setToolTip(
        "开启后，WinBox 隐藏到托盘且空闲 30 秒会释放主窗口、页面和图标缓存，只保留已开启的常驻功能。\n"
        "优点：长期待机时可减少内存占用。缺点：再次打开主窗口需要重新创建页面，首次恢复会稍慢。\n"
        "如果电脑内存充足，或希望托盘恢复主窗口更快，建议关闭。"
    )
    layout.addWidget(window.auto_optimize_memory_enabled)

    close_action_row = QHBoxLayout()
    close_action_row.setContentsMargins(0, 0, 0, 0)
    close_action_row.setSpacing(window.scale_manager.px(10))
    close_action_label = QLabel("关闭按钮行为", container)
    close_action_label.setMinimumWidth(window.scale_manager.px(86))
    close_action_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    window.close_button_action_combo = QComboBox(container)
    window.close_button_action_combo.addItem("首次询问", "ask")
    window.close_button_action_combo.addItem("关闭软件", "exit")
    window.close_button_action_combo.addItem("最小化到托盘", "tray")
    window.close_button_action_combo.setToolTip(
        "控制点击 WinBox 标题栏关闭按钮后的行为。首次询问会在下次关闭时让你选择；"
        "关闭软件会退出后台服务；最小化到托盘会继续在后台运行。"
    )
    close_action_row.addWidget(close_action_label)
    close_action_row.addWidget(window.close_button_action_combo, 1)
    layout.addLayout(close_action_row)

    # ── 配置管理 ──────────────────────────────────────────────
    layout.addWidget(create_separator(container))
    layout.addWidget(create_settings_section_title("配置管理", container))

    config_btn_layout = QHBoxLayout()
    config_btn_layout.setSpacing(window.scale_manager.px(8))
    config_btn_layout.setContentsMargins(0, 0, 0, 0)
    window.export_software_settings_btn = create_settings_button("导出软件设置", container, "toolbar")
    window.export_software_settings_btn.setToolTip(
        "导出全局设置、下载设置和代理设置为一个分享包（.winboxsoftwareset）。\n"
        "适用于备份当前软件配置，或迁移到新版本。"
    )
    window.export_software_settings_btn.setMaximumWidth(window.scale_manager.px(120))
    window.import_software_settings_btn = create_settings_button("导入软件设置", container, "toolbar")
    window.import_software_settings_btn.setToolTip(
        "从分享包导入软件设置，会按当前版本默认值合并：\n"
        "同名配置项用导入内容替换，新版本新增的配置项保留默认值。"
    )
    window.import_software_settings_btn.setMaximumWidth(window.scale_manager.px(120))
    config_btn_layout.addWidget(window.export_software_settings_btn)
    config_btn_layout.addWidget(window.import_software_settings_btn)
    config_btn_layout.addStretch()
    layout.addLayout(config_btn_layout)

    user_btn_layout = QHBoxLayout()
    user_btn_layout.setSpacing(window.scale_manager.px(8))
    user_btn_layout.setContentsMargins(0, 0, 0, 0)
    window.export_user_config_btn = create_settings_button("导出用户配置", container, "toolbar")
    window.export_user_config_btn.setToolTip(
        "导出全部用户配置和关联资源（脚本、图标等）为一个分享包（.winboxusercfg）。\n"
        "包含：软件配置列表、更新设置、常用设置、快捷命令、常用文件。"
    )
    window.export_user_config_btn.setMaximumWidth(window.scale_manager.px(120))
    window.import_user_config_btn = create_settings_button("导入用户配置", container, "toolbar")
    window.import_user_config_btn.setToolTip(
        "从分享包导入用户配置，按名称合并各分类：\n"
        "同名项目替换内容，不同名项目保留并追加；资源文件相同跳过，不同暂时覆盖。\n"
        "点击设置窗口「确定」后保留，「取消」可恢复旧资源。"
    )
    window.import_user_config_btn.setMaximumWidth(window.scale_manager.px(120))
    user_btn_layout.addWidget(window.export_user_config_btn)
    user_btn_layout.addWidget(window.import_user_config_btn)
    user_btn_layout.addStretch()
    layout.addLayout(user_btn_layout)

    layout.addWidget(create_hint_label(
        "软件设置包含界面缩放、字体、热键、下载路径、代理等软件行为配置；\n"
        "用户配置包含你自己添加的软件下载项、常用设置和快捷命令及其资源文件。",
        container,
    ))

    # ── 关于 ──────────────────────────────────────────────────
    layout.addWidget(create_separator(container))
    layout.addWidget(create_settings_section_title("关于", container))

    window.update_notes_btn = create_settings_button("更新说明", container, "toolbar")
    window.update_notes_btn.setToolTip("查看 WinBox 每个版本的主要功能变更、问题修复和已知限制。")
    window.update_notes_btn.setMaximumWidth(window.scale_manager.px(120))

    window.create_desktop_shortcut_btn = create_settings_button("在桌面生成快捷方式", container, "toolbar")
    window.create_desktop_shortcut_btn.setToolTip(
        "在 Windows 桌面创建 WinBox 快捷方式，方便从桌面或开始菜单快速启动。"
    )
    window.create_desktop_shortcut_btn.setMaximumWidth(window.scale_manager.px(140))

    window.remove_startup_firewall_rules_btn = create_settings_button("删除 WinBox 防火墙规则", container, "toolbar")
    window.remove_startup_firewall_rules_btn.setToolTip(
        "删除 WinBox 启动时为主程序、脚本宿主、aria2 和内置 curl 添加的出站放行规则。\n"
        "删除后这些组件可能无法联网；重启 WinBox 并同意管理员授权后会重新创建。\n"
        "不会删除更新软件或你手动添加的防火墙规则。"
    )
    window.remove_startup_firewall_rules_btn.setMaximumWidth(window.scale_manager.px(180))

    about_btn_layout = QHBoxLayout()
    about_btn_layout.setContentsMargins(0, 0, 0, 0)
    about_btn_layout.setSpacing(window.scale_manager.px(8))
    about_btn_layout.addWidget(window.update_notes_btn)
    about_btn_layout.addWidget(window.create_desktop_shortcut_btn)
    about_btn_layout.addWidget(window.remove_startup_firewall_rules_btn)
    about_btn_layout.addStretch()
    layout.addLayout(about_btn_layout)

    layout.addStretch()

    return page
