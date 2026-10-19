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
from modules.ui_scale_manager import UiScaleManager
from .settings_widgets import (
    create_hint_label,
    create_separator,
    create_settings_button,
    create_settings_scroll_page,
    create_settings_section_title,
)


def build_global_page(window):
    """创建设置窗口里的"全局设置"页面。

    主要作用：编辑整体界面缩放、字体、快捷命令热键、常驻行为、开机启动、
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

    scale_row = QHBoxLayout()
    scale_row.setContentsMargins(0, 0, 0, 0)
    window.scale_manager.bind_layout(scale_row, margins=(0, 0, 0, 0), spacing=10)
    scale_label = QLabel("界面缩放", container)
    window.scale_manager.bind_metrics(scale_label, min_width=86)
    window.ui_scale_combo = QComboBox(container)
    for level, label in zip(UiScaleManager.GLOBAL_LEVELS, ("标准", "较大", "大", "特大")):
        window.ui_scale_combo.addItem(f"{label}（{level}%）", level)
    window.ui_scale_combo.setToolTip(
        "在 Windows 显示缩放的基础上，同时调整 WinBox 的文字与控件大小。\n"
        "首次打开按屏幕自动推荐，之后沿用保存的档位；信息窗口文字仍可单独缩放。"
    )
    scale_row.addWidget(scale_label)
    scale_row.addWidget(window.ui_scale_combo, 1)
    layout.addLayout(scale_row)

    font_row = QHBoxLayout()
    font_row.setContentsMargins(0, 0, 0, 0)
    window.scale_manager.bind_layout(font_row, margins=(0, 0, 0, 0), spacing=10)
    font_label = QLabel("界面字体", container)
    window.scale_manager.bind_metrics(font_label, min_width=86)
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

    # ── 行为设置 ──────────────────────────────────────────────
    layout.addWidget(create_separator(container))
    layout.addWidget(create_settings_section_title("行为设置", container))

    hotkey_row = QHBoxLayout()
    hotkey_row.setContentsMargins(0, 0, 0, 0)
    window.scale_manager.bind_layout(hotkey_row, margins=(0, 0, 0, 0), spacing=10)
    window.launcher_hotkey_enabled = QCheckBox(container)
    window.launcher_hotkey_enabled.setToolTip("勾选后启用快捷命令弹窗快捷键；取消勾选则关闭该快捷键，不再系统级拦截按键。")
    window.launcher_hotkey_enabled.toggled.connect(lambda checked: window.launcher_hotkey_edit.setEnabled(checked))
    hotkey_label = QLabel("快捷命令弹窗快捷键", container)
    window.scale_manager.bind_metrics(hotkey_label, min_width=86)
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
    window.scale_manager.bind_layout(close_action_row, margins=(0, 0, 0, 0), spacing=10)
    close_action_label = QLabel("关闭按钮行为", container)
    window.scale_manager.bind_metrics(close_action_label, min_width=86)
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
    window.scale_manager.bind_layout(config_btn_layout, margins=(0, 0, 0, 0), spacing=8)
    config_btn_layout.setContentsMargins(0, 0, 0, 0)
    window.export_software_settings_btn = create_settings_button("导出软件设置", container, "toolbar")
    window.export_software_settings_btn.setToolTip(
        "导出全局设置、下载设置和代理设置为一个分享包（.winboxsoftwareset）。\n"
        "适用于备份当前软件配置，或迁移到新版本。"
    )
    window.import_software_settings_btn = create_settings_button("导入软件设置", container, "toolbar")
    window.import_software_settings_btn.setToolTip(
        "从分享包导入软件设置，会按当前版本默认值合并：\n"
        "同名配置项用导入内容替换，新版本新增的配置项保留默认值。"
    )
    config_btn_layout.addWidget(window.export_software_settings_btn)
    config_btn_layout.addWidget(window.import_software_settings_btn)
    config_btn_layout.addStretch()
    layout.addLayout(config_btn_layout)

    user_btn_layout = QHBoxLayout()
    window.scale_manager.bind_layout(user_btn_layout, margins=(0, 0, 0, 0), spacing=8)
    user_btn_layout.setContentsMargins(0, 0, 0, 0)
    window.export_user_config_btn = create_settings_button("导出用户配置", container, "toolbar")
    window.export_user_config_btn.setToolTip(
        "导出全部用户配置和关联资源（脚本、图标等）为一个分享包（.winboxusercfg）。\n"
        "包含：软件配置列表、更新设置、常用设置、快捷命令、常用文件。"
    )
    window.import_user_config_btn = create_settings_button("导入用户配置", container, "toolbar")
    window.import_user_config_btn.setToolTip(
        "从分享包导入用户配置，按名称合并各分类：\n"
        "同名项目替换内容，不同名项目保留并追加；资源文件相同跳过，不同暂时覆盖。\n"
        "点击设置窗口「确定」后保留，「取消」可恢复旧资源。"
    )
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

    window.export_error_logs_btn = create_settings_button("导出错误日志", container, "toolbar")
    window.export_error_logs_btn.setToolTip("导出最近 7 天的错误和可捕获的崩溃记录；重开软件后也可导出。\n不保存普通进度或成功消息，过期日志自动清理。")
    layout.addWidget(window.export_error_logs_btn, alignment=Qt.AlignLeft)
    layout.addWidget(create_hint_label("只记录错误，默认保留 7 天。启动、记录错误或导出时自动清理过期记录；异常大量报错时会控制日志体积。", container))
    from .error_log_controller import ErrorLogController
    window._error_log_controller = ErrorLogController(window, window.export_error_logs_btn)

    window.update_notes_btn = create_settings_button("更新说明", container, "toolbar")
    window.update_notes_btn.setToolTip("查看 WinBox 每个版本的主要功能变更、问题修复和已知限制。")

    window.create_desktop_shortcut_btn = create_settings_button("在桌面生成快捷方式", container, "toolbar")
    window.create_desktop_shortcut_btn.setToolTip(
        "在 Windows 桌面创建 WinBox 快捷方式，方便从桌面或开始菜单快速启动。"
    )

    window.remove_startup_firewall_rules_btn = create_settings_button("删除 WinBox 防火墙规则", container, "toolbar")
    window.remove_startup_firewall_rules_btn.setToolTip(
        "删除 WinBox 启动时为主程序、脚本宿主、aria2 和内置 curl 添加的出站放行规则。\n"
        "删除后这些组件可能无法联网；重启 WinBox 并同意管理员授权后会重新创建。\n"
        "不会删除更新软件或你手动添加的防火墙规则。"
    )

    about_btn_layout = QHBoxLayout()
    about_btn_layout.setContentsMargins(0, 0, 0, 0)
    window.scale_manager.bind_layout(about_btn_layout, margins=(0, 0, 0, 0), spacing=8)
    window.check_app_updates_btn = create_settings_button("WinBox \u66f4\u65b0", container, "toolbar")
    window.check_app_updates_btn.setToolTip("\u68c0\u67e5 WinBox \u672c\u8eab\u7684\u65b0\u7248\u672c\uff0c\u4e0d\u4f1a\u81ea\u52a8\u8986\u76d6\u5f53\u524d\u7a0b\u5e8f\u3002")
    window.check_app_updates_btn.clicked.connect(
        lambda: window._select_category(window.category_buttons.index(window.app_update_btn)))
    about_btn_layout.addWidget(window.check_app_updates_btn)
    about_btn_layout.addWidget(window.update_notes_btn)
    about_btn_layout.addWidget(window.create_desktop_shortcut_btn)
    about_btn_layout.addWidget(window.remove_startup_firewall_rules_btn)
    about_btn_layout.addStretch()
    layout.addLayout(about_btn_layout)

    layout.addStretch()

    return page
