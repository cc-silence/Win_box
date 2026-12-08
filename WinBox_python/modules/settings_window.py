import subprocess
import sys
import re
import copy
import threading
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QPalette
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QFileDialog,
    QFrame,
    QLabel,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .config_manager import ConfigManager, DownloadConfigManager
from .config_services.software_share_package import SoftwareSharePackageManager
from .config_services.quick_settings_share_package import QuickSettingsSharePackageManager
from .config_services.quick_settings_manager import QuickSettingsManager
from .config_services.quick_settings_manager import QuickSettingsItem
from .config_services.command_items_manager import CommandItemsManager
from .config_services.command_items_share_package import CommandItemsSharePackageManager
from .config_services.shortcut_files_manager import ShortcutFilesManager
from .config_services.shortcut_files_share_package import ShortcutFilesSharePackageManager
from .config_services.software_settings_share_package import SoftwareSettingsSharePackageManager
from .config_services.user_config_share_package import UserConfigSharePackageManager
from .settings_pages.category_factories import (
    build_proxy_page, build_download_page, build_update_page,
    build_software_items_page,
    build_quick_settings_page,
    restore_quick_settings,
    restore_command_items,
    build_shortcut_command_page,
    restore_shortcut_files,
    build_app_update_page,
)
from .settings_pages.global_settings_page import build_global_page
from .config_services.software_items_manager import SoftwareItemsConfigManager
from .config_services.proxy_config_manager import ProxyConfigManager
from .feature_policy import CAPABILITY_NETWORK_DOWNLOAD, FeaturePolicy
from .update_services.update_settings_manager import UpdateSettingsManager
from .settings_pages.folder_dialogs import ConfirmDialog, MessageDialog
from .settings_pages.dialog_lifetime import temporary_dialog
from .config_services.software_item_tree import (
    collect_errors,
    prepare_software_items_tree,
)
from .config_services.software_item_io import SoftwareItemImporterExporter
from .dialog_theme import build_base_stylesheet
from .dialog_theme import extract_selector_property
from .settings_pages.settings_widgets import (
    create_settings_button,
    refresh_settings_tool_button_icons,
    setup_theme_combo,
)
from .settings_pages.script_help_dialog import show_script_help_dialog
from .settings_pages.update_notes_dialog import show_update_notes_dialog
from .settings_pages.settings_appearance_controller import SettingsAppearanceController
from .settings_pages.settings_edit_session import SettingsEditSession
from .settings_pages.settings_leave_guard import UserSettingsLeaveGuard
from .settings_pages.software_settings_autosave import SoftwareSettingsAutosave, suspend_software_autosave
from .settings_pages.settings_update_options_controller import SettingsUpdateOptionsController
from .ui_scale_manager import UiScaleManager
from .common_widgets.settings_nav_panel import SettingsNavPanel
from .common_widgets.frameless_dialog import FramelessDialog
from .ui_layout import (
    DIALOG_CONTENT_MARGINS,
    DIALOG_BUTTON_MARGINS,
    apply_dialog_content_margins,
    apply_dialog_button_margins,
)


class SettingsWindow(FramelessDialog):
    # 主题保存成功后发出信号，主窗口收到后立即加载对应 QSS 文件。
    themeChanged = Signal(str)
    # 缩放预览和保存时发出信号，主窗口收到后按同一个缩放管理器应用字体和运行时尺寸。
    uiScaleChanged = Signal(int)
    # 缩放或字体预览时发出完整外观信号，主窗口可用未保存的字体即时刷新。
    uiAppearanceChanged = Signal(int, str, int)
    # 软件配置列表或下载配置保存成功后发出信号，主窗口收到后刷新软件下载页面。
    softwareItemsChanged = Signal()
    downloadConfigChanged = Signal()
    updateOptionsChanged = Signal()
    proxyConfigChanged = Signal()
    quickSettingsChanged = Signal()
    commandItemsChanged = Signal()
    shortcutFilesChanged = Signal()
    launcherHotkeyChanged = Signal(str)
    runtimeSettingsChanged = Signal()
    startupFirewallRemovalFinished = Signal(bool, object)

    def __init__(self, parent=None, embedded=False):
        # FramelessDialog 已搭建无边框外壳(标题栏/关闭按钮/缩放区/四角拖拽)，子类只需替换 content/button 区域。
        # 设置窗口会在 _build_settings_layout() 中加载完整设置主题，不能先复制主窗口的
        # 大型 QSS 再立即覆盖，否则首次打开会额外触发一次整窗 polish。
        super().__init__("设置", parent, translucent_background=False, inherit_parent_stylesheet=False)
        self._embedded_page = bool(embedded)
        self.setObjectName("settingsWindow")
        # 设置窗口内容较多，不能创建透明分层原生窗口；首帧或主线程卡顿时它可能露出黑色缓冲。
        # 根窗口改为不透明背景，window_frame 仍负责具体主题边框和内容。
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAutoFillBackground(True)
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        # 设置窗口只负责编辑配置；真正读写文件的细节交给 ConfigManager，避免窗口代码里散落文件操作。
        self.config_manager = ConfigManager()
        self.download_config_manager = DownloadConfigManager()
        self.software_items_manager = SoftwareItemsConfigManager()
        self.update_settings_manager = UpdateSettingsManager()
        self.share_package_manager = SoftwareSharePackageManager(self.software_items_manager)
        self.software_item_io = SoftwareItemImporterExporter(
            self.software_items_manager,
            self.share_package_manager,
            self.update_settings_manager,
            show_message=self._show_message_dialog,
            confirm=self._confirm_dialog,
            get_save_file_name=self._get_save_file_name,
            get_open_file_name=self._get_open_file_name,
            get_open_file_names=self._get_open_file_names,
        )
        self.config = self.config_manager.load()
        # 必须在构建设置导航前确定模式；主机模式会据此跳过代理和下载设置页创建。
        self.feature_policy = FeaturePolicy.from_config(self.config)
        self.download_config = self.download_config_manager.load()
        self.software_items_config = self.software_items_manager.load()
        self.update_settings_config = self.update_settings_manager.load()
        self.proxy_config_manager = ProxyConfigManager()
        # 页面可延迟创建，但配置管理器必须立即存在，供确定、取消和分享服务使用。
        self._quick_settings_manager = QuickSettingsManager()
        self._command_items_manager = CommandItemsManager()
        self._shortcut_files_manager = ShortcutFilesManager()
        self._edit_session = SettingsEditSession(self)
        # 分享包资源会在导入时暂时写入，确定后提交、取消后按相反顺序恢复。
        self._import_resource_transactions = []
        self.software_items_dirty = False
        self.original_theme_name = self.config.get("ui", "theme", fallback=self.config_manager.DEFAULT_THEME_LABEL)
        self.original_ui_scale = UiScaleManager.clamp_global_scale(self.config.get("ui", "scale", fallback="96"))
        self.original_tree_scale = self.software_items_manager.clamp_ui_scale(
            self.software_items_config.get("ui_scale", 100)
        )
        self.original_font = self.config.get("ui", "font", fallback="default")
        self.original_font_size = UiScaleManager.clamp_font_size(self.config.get("ui", "font_size", fallback="10"))
        self.scale_manager = UiScaleManager(self.original_ui_scale, self.original_font, self.original_font_size)
        self._appearance_ctrl = SettingsAppearanceController(self)
        self._update_options_ctrl = SettingsUpdateOptionsController(self)
        self.category_buttons = []
        # 高频首屏之外的设置页按分类延迟创建；键保持与导航和 QStackedWidget 的下标一致。
        self._lazy_category_builders = {}
        # 仅在当前软件运行期间记住最后打开的设置分类；不写入配置，重启后仍从全局设置开始。
        self._selected_category_index = 0

        self.setMinimumSize(880, 560)
        self.resize(900, 600)
        self.setWindowModality(Qt.ApplicationModal)

        # 替换 FramelessDialog 默认的 content/button 布局为设置窗口专属布局
        self._build_settings_layout()
        self.quick_settings_share_io = QuickSettingsSharePackageManager(
            self._quick_settings_manager,
            show_message=self._show_message_dialog,
            confirm=self._confirm_dialog,
            get_save_file_name=self._get_save_file_name,
            get_open_file_name=self._get_open_file_name,
        )
        self.command_items_share_io = CommandItemsSharePackageManager(
            self._command_items_manager,
            show_message=self._show_message_dialog,
            confirm=self._confirm_dialog,
            get_save_file_name=self._get_save_file_name,
            get_open_file_name=self._get_open_file_name,
        )
        self.shortcut_files_share_io = ShortcutFilesSharePackageManager(
            self._shortcut_files_manager,
            show_message=self._show_message_dialog,
            confirm=self._confirm_dialog,
            get_save_file_name=self._get_save_file_name,
            get_open_file_name=self._get_open_file_name,
        )
        self.software_settings_share_io = SoftwareSettingsSharePackageManager(
            self.config_manager,
            self.download_config_manager,
            self.proxy_config_manager,
            show_message=self._show_message_dialog,
            confirm=self._confirm_dialog,
            get_save_file_name=self._get_save_file_name,
            get_open_file_name=self._get_open_file_name,
        )
        self.user_config_share_io = UserConfigSharePackageManager(
            self.software_items_manager,
            self.update_settings_manager,
            self._quick_settings_manager,
            self._command_items_manager,
            self._shortcut_files_manager,
            show_message=self._show_message_dialog,
            confirm=self._confirm_dialog,
            get_save_file_name=self._get_save_file_name,
            get_open_file_name=self._get_open_file_name,
            ask_shortcut_files_mode=self._ask_shortcut_files_mode,
            shortcut_files_merge=self.shortcut_files_share_io.merge_list,
        )
        self._wrap_tooltips()
        self._load_values(apply_appearance=False)
        self._connect_signals()
        self._select_category(0)
        self._capture_edit_snapshot()
        self._settings_source_signature = self._current_settings_source_signature()
        self._software_autosave = SoftwareSettingsAutosave(self)
        self._user_changes = UserSettingsLeaveGuard(self)
        self.close_btn.clicked.disconnect(self.reject)
        self.close_btn.clicked.connect(self._user_changes.close_requested)

    def _base_stylesheet(self, light_theme=False, theme_name=None):
        """构建设置窗口样式，并显式覆盖根窗口的透明背景规则。"""
        self.scale_manager.publish(self)
        self.scale_manager.publish(self.window_frame)
        self.scale_manager.apply_bound_metrics(self.window_frame)
        stylesheet = build_base_stylesheet(self.config_manager, light_theme, theme_name, self.scale_manager)
        frame_background = extract_selector_property(
            stylesheet,
            "#settingsWindowFrame",
            "background-color",
            "#f5f6fa" if light_theme else "#181b1f",
        )
        return f"{stylesheet}\n\n#settingsWindow {{ background-color: {frame_background}; }}"

    def _apply_opaque_background(self, stylesheet, light_theme):
        """用当前主题框架色填充不透明根窗口，避免首帧出现系统黑色底图。"""
        value = extract_selector_property(
            stylesheet,
            "#settingsWindowFrame",
            "background-color",
            "#f5f6fa" if light_theme else "#181b1f",
        )
        rgb_match = re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", value)
        color = QColor(
            int(rgb_match.group(1)),
            int(rgb_match.group(2)),
            int(rgb_match.group(3)),
        ) if rgb_match else QColor(value)
        if not color.isValid():
            color = QColor("#f5f6fa" if light_theme else "#181b1f")
        palette = self.palette()
        palette.setColor(QPalette.Window, color)
        self.setPalette(palette)

    def _show_message_dialog(self, parent, title, message):
        """给配置导入导出服务使用的消息弹窗回调。

        参数：parent 是父窗口；title/message 是用户可见提示内容。
        返回值：无。
        副作用：只显示项目统一风格弹窗，不修改配置或界面状态。
        """
        with temporary_dialog(MessageDialog(title, message, self._visible_dialog_parent(parent))) as dialog:
            dialog.exec()

    def _confirm_dialog(self, parent, title, message):
        """给配置导入导出服务使用的确认弹窗回调。

        参数：parent 是父窗口；title/message 是用户可见确认内容。
        返回值：用户点击确定返回 True，否则返回 False。
        副作用：只显示项目统一风格确认弹窗，不修改配置或界面状态。
        """
        with temporary_dialog(ConfirmDialog(title, message, self._visible_dialog_parent(parent))) as dialog:
            return dialog.exec() == ConfirmDialog.Accepted

    def _ask_shortcut_files_mode(self, parent):
        """给用户配置导入服务使用的常用文件导入方式弹窗回调。

        参数：parent 是父窗口。
        返回值："merge"、"replace" 或 None（用户取消）。
        副作用：弹窗让用户选择常用文件导入方式，不修改配置。
        """
        from .settings_pages.folder_dialogs import MessageDialog

        target = self._visible_dialog_parent(parent)
        with temporary_dialog(MessageDialog(
            "常用文件导入方式",
            "常用文件列表需要选择导入方式：\n\n"
            "「合并」：同名项目替换内容，不同名项目保留并追加。\n"
            "「替换」：直接覆盖当前常用文件列表。",
            target,
        )) as dialog:
            merge_btn = QPushButton("合并")
            merge_btn.setObjectName("settingsMergeButton")
            replace_btn = QPushButton("替换")
            replace_btn.setObjectName("settingsSecondaryButton")
            cancel_btn = QPushButton("取消")
            cancel_btn.setObjectName("settingsSecondaryButton")
            btn_layout = QHBoxLayout()
            btn_layout.addStretch()
            btn_layout.addWidget(merge_btn)
            btn_layout.addWidget(replace_btn)
            btn_layout.addWidget(cancel_btn)

            if hasattr(dialog, 'button_layout') and dialog.button_layout is not None:
                while dialog.button_layout.count():
                    item = dialog.button_layout.takeAt(0)
                    if item.widget():
                        item.widget().hide()
                dialog.button_layout.addLayout(btn_layout)

            result = {"mode": None}

            def on_replace():
                result["mode"] = "replace"
                dialog.accept()

            def on_merge():
                result["mode"] = "merge"
                dialog.accept()

            def on_cancel():
                dialog.reject()

            replace_btn.clicked.connect(on_replace)
            merge_btn.clicked.connect(on_merge)
            cancel_btn.clicked.connect(on_cancel)

            if dialog.exec():
                return result["mode"]
        return None

    def _visible_dialog_parent(self, parent):
        """返回嵌入式设置页面实际可见的主窗口。

        参数：parent 是服务层传回的逻辑父对象，通常为隐藏的 SettingsWindow。
        返回值：独立设置窗口时返回原父对象；嵌入主界面时返回实际主窗口。
        副作用：无，只用于让文件选择和提示对话框的焦点回到可见窗口。
        """
        if parent is self and self.window_frame.parent() is not self:
            return self.window_frame.window()
        return parent

    def _restore_visible_dialog_parent(self, parent):
        """文件选择器关闭后恢复实际主窗口前台，避免嵌入设置页把窗口置底。"""
        target = self._visible_dialog_parent(parent)
        if target is None:
            return
        target.raise_()
        target.activateWindow()

    def _get_save_file_name(self, parent, title, start_path, file_filter):
        """打开保存文件选择器，并在关闭后恢复嵌入主窗口焦点。"""
        target = self._visible_dialog_parent(parent)
        try:
            return QFileDialog.getSaveFileName(target, title, start_path, file_filter)
        finally:
            self._restore_visible_dialog_parent(parent)

    def _get_open_file_name(self, parent, title, start_path, file_filter):
        """打开单文件选择器，并在关闭后恢复嵌入主窗口焦点。"""
        target = self._visible_dialog_parent(parent)
        try:
            return QFileDialog.getOpenFileName(target, title, start_path, file_filter)
        finally:
            self._restore_visible_dialog_parent(parent)

    def _get_open_file_names(self, parent, title, start_path, file_filter):
        """打开多文件选择器，并在关闭后恢复嵌入主窗口焦点。"""
        target = self._visible_dialog_parent(parent)
        try:
            return QFileDialog.getOpenFileNames(target, title, start_path, file_filter)
        finally:
            self._restore_visible_dialog_parent(parent)

    def _build_settings_layout(self):
        # FramelessDialog 已搭建 title_bar + grips；这里替换默认 content/button 布局为设置窗口专属布局。
        self.frame_layout.removeItem(self.content_layout)
        self.frame_layout.removeItem(self.button_layout)

        # 左栏贯穿整个窗口主体；右栏再分成页面堆栈和底部操作区。
        # 不能把按钮区单独追加到 frame_layout，否则左栏会在按钮区上方提前结束。
        self.content_layout = QHBoxLayout()
        content_left, content_top, content_right, _ = DIALOG_CONTENT_MARGINS
        self.content_layout.setContentsMargins(content_left, content_top, content_right, 0)
        self.content_layout.setSpacing(12)
        self.frame_layout.addLayout(self.content_layout, 1)

        # 使用通用侧边栏导航面板，带分组标题和图标按钮
        self.nav_panel = SettingsNavPanel(self.window_frame)
        self.scale_manager.bind_metrics(self.nav_panel, min_width=130)
        self.content_layout.addWidget(self.nav_panel)

        # 一级标题明确左侧是设置导航，而不是右侧页面的辅助说明。
        self.nav_panel.add_title("设置")

        # 软件设置分组
        self.nav_panel.add_section("软件设置")
        self.global_btn = self.nav_panel.add_button("全局设置", ":/icons/images/icons/cil-settings.png")
        self.proxy_btn = self.nav_panel.add_button("代理设置", ":/icons/images/icons/cil-link-alt.png")
        self.download_btn = self.nav_panel.add_button("下载设置", ":/icons/images/icons/cil-cloud-download.png")
        if not self.feature_policy.allows(CAPABILITY_NETWORK_DOWNLOAD):
            # 隐藏后由 Qt 布局自动收拢；按钮顺序仍保留，避免现有堆栈页下标错位。
            self.proxy_btn.hide()
            self.download_btn.hide()
        self.nav_panel.add_spacing()

        # 用户设置分组
        self.nav_panel.add_section("用户设置")
        self.software_items_btn = self.nav_panel.add_button("软件配置列表", ":/icons/images/icons/cil-description.png")
        self.update_btn = self.nav_panel.add_button("更新设置", ":/icons/images/icons/cil-reload.png")
        self.quick_settings_btn = self.nav_panel.add_button("常用脚本列表", ":/icons/images/icons/cil-star.png")
        self.command_items_btn = self.nav_panel.add_button("快捷命令", ":/icons/images/icons/cil-terminal.png")
        self.nav_panel.add_spacing()
        self.nav_panel.add_section("WinBox")
        self.app_update_btn = self.nav_panel.add_button("WinBox \u66f4\u65b0", ":/icons/images/icons/cil-reload.png")
        self.nav_panel.add_stretch()

        # 保持对外接口兼容：category_buttons 列表供 settings_page_host 等外部代码使用
        self.category_buttons = self.nav_panel.buttons

        # 右侧页面和页脚必须放在同一列，确保左侧导航栏可以持续到窗口底部。
        right_layout = QVBoxLayout()
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        self.content_layout.addLayout(right_layout, 1)

        self.pages = QStackedWidget(self.window_frame)
        right_layout.addWidget(self.pages, 1)
        self.pages.addWidget(build_global_page(self))
        if self.feature_policy.allows(CAPABILITY_NETWORK_DOWNLOAD):
            # 仅普通模式导入并构建联网设置页，主机模式首次打开设置不会加载这些控件模块。
            self.pages.addWidget(QWidget(self.pages))
            self._lazy_category_builders[1] = build_proxy_page
            self.pages.addWidget(QWidget(self.pages))
            self._lazy_category_builders[2] = build_download_page
        else:
            # 主机模式不创建代理/下载设置控件，仅保留轻量占位页维持既有分类索引。
            self.pages.addWidget(QWidget(self.pages))
            self.pages.addWidget(QWidget(self.pages))
        # 软件配置树会递归创建节点并读取用户图标；首屏全局设置不需要它，延迟到用户
        # 首次点击该分类时再构建，避免首次打开设置被大量树节点阻塞。
        self.pages.addWidget(QWidget(self.pages))
        self._lazy_category_builders[3] = build_software_items_page
        self.pages.addWidget(QWidget(self.pages))
        self._lazy_category_builders[4] = build_update_page
        # 常用脚本网格会创建大量卡片和图标，首次打开设置时不需要立即构建。
        # 先保留轻量占位页，用户点击该分类时由 _ensure_category_page() 原位替换。
        self.pages.addWidget(QWidget(self.pages))
        self._lazy_category_builders[5] = build_quick_settings_page
        # 命令和文件分类内会生成两组资源图标网格，首次打开设置时保持为占位页。
        self.pages.addWidget(QWidget(self.pages))
        self._lazy_category_builders[6] = build_shortcut_command_page
        self.pages.addWidget(QWidget(self.pages))
        self._lazy_category_builders[7] = build_app_update_page

        # 底部按钮区只属于右栏；其背景和右下圆角由 settingsButtonPanel 的主题 QSS 控制。
        self.button_panel = QFrame(self.window_frame)
        self.button_panel.setObjectName("settingsButtonPanel")
        self.button_layout = QHBoxLayout(self.button_panel)
        self.button_layout.setContentsMargins(*DIALOG_BUTTON_MARGINS)
        self.button_layout.addStretch()
        self.ok_btn = create_settings_button("确定", self, "primary")
        self.cancel_btn = create_settings_button("取消", self, "secondary")
        self.scale_manager.bind_metrics(self.ok_btn, min_width=88, min_height=32)
        self.scale_manager.bind_metrics(self.cancel_btn, min_width=88, min_height=32)
        self.ok_btn.setDefault(False)
        self.ok_btn.setAutoDefault(False)
        self.cancel_btn.setAutoDefault(False)
        self.button_layout.addWidget(self.ok_btn)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(self.cancel_btn)
        self.autosave_status_label = QLabel(self.window_frame)
        self.autosave_status_label.setWordWrap(True)
        self.autosave_status_label.hide()
        right_layout.addWidget(self.autosave_status_label)
        right_layout.addWidget(self.button_panel)

        initial_theme = self.config.get("ui", "theme", fallback=self.config_manager.DEFAULT_THEME_LABEL)
        self.setProperty("settingsLightTheme", "light" in str(initial_theme).lower())
        self.default_window_stylesheet = self._base_stylesheet(
            "light" in str(initial_theme).lower(),
            initial_theme,
        )
        # 嵌入主窗口时真正可见的是 window_frame，稍后由 SettingsPageHost 应用一次
        # QSS。此处给隐藏外壳再设一遍完整样式会造成首次打开的重复 polish。
        self._active_settings_stylesheet = self.default_window_stylesheet
        if not self._embedded_page:
            self.setStyleSheet(self.default_window_stylesheet)
        self.nav_panel.set_light_theme("light" in str(initial_theme).lower())
        refresh_settings_tool_button_icons(self, "light" in str(initial_theme).lower())
        self._apply_opaque_background(
            self.default_window_stylesheet,
            "light" in str(initial_theme).lower(),
        )

    def _create_category_button(self, text):
        """已弃用；分类按钮改由 SettingsNavPanel 统一创建。保留兼容入口避免外部误用时报错。"""
        raise RuntimeError("_create_category_button 已弃用，请使用 nav_panel.add_button()")

    def _setup_theme_combo(self, light_theme=False):
        setup_theme_combo(self.theme_combo, light_theme)

    def sync_runtime_theme(self, theme_name):
        """让设置页预览跟随主窗口当前运行主题。

        参数：theme_name 是主窗口当前实际使用的主题名称。
        返回值：无。
        副作用：只更新主题下拉框、设置页 QSS、导航图标和滑块外观，不写入配置，也不改变
        本次设置会话的原始快照；用户点击确定或取消时仍按正常提交/恢复流程处理。
        调用限制：主窗口切换到嵌入设置页后调用，不能用磁盘主题值替代当前运行主题。
        """
        if not theme_name:
            return
        with QSignalBlocker(self.theme_combo):
            self.theme_combo.setCurrentText(str(theme_name))
        self._appearance_ctrl.apply_theme_preview(str(theme_name))

    def _wrap_tooltips(self):
        """保留兼容入口；Tooltip 已由应用级公共策略在显示时统一格式化。"""

    def _connect_signals(self):
        # 分类按钮切换右侧堆栈页面。
        for index, button in enumerate(self.category_buttons):
            button.clicked.connect(lambda checked=False, i=index: self._select_category(i))
        self.theme_combo.currentTextChanged.connect(self._appearance_ctrl.preview_theme)
        self.ui_scale_combo.currentIndexChanged.connect(self._appearance_ctrl.preview_ui_scale)
        self.ui_font_combo.currentIndexChanged.connect(self._appearance_ctrl.preview_font)
        self.ok_btn.clicked.connect(self._accept_settings)
        self.cancel_btn.clicked.connect(self.reject)
        # 全局设置页配置管理按钮
        self.export_software_settings_btn.clicked.connect(self._export_software_settings)
        self.import_software_settings_btn.clicked.connect(self._import_software_settings)
        self.export_user_config_btn.clicked.connect(self._export_user_config)
        self.import_user_config_btn.clicked.connect(self._import_user_config)
        self.create_desktop_shortcut_btn.clicked.connect(self._create_desktop_shortcut)
        self.remove_startup_firewall_rules_btn.clicked.connect(self._remove_startup_firewall_rules)
        self.startupFirewallRemovalFinished.connect(self._on_startup_firewall_removal_finished)
        self.update_notes_btn.clicked.connect(lambda: show_update_notes_dialog(self))
        # close_btn 和标题栏拖拽已由 FramelessDialog 基类处理，这里不再重复连接。

    @suspend_software_autosave
    def _load_values(self, apply_appearance=True):
        """将当前配置回显到已创建的设置控件。

        参数：apply_appearance 表示是否重新应用设置页主题预览。返回值：无。
        副作用：修改界面控件的当前值并在末尾应用一次外观预览，不写入配置。
        调用限制：回显期间必须阻断外观控件信号，否则清空主题下拉框、批量设置缩放值会
        多次触发完整 QSS 重建，造成每次重新进入设置页明显卡顿。
        """
        # 先完成所有外观值回显，最后仅用最终值执行一次主题和缩放预览。
        # 保持 blocker 引用到函数结束，确保 Qt 不会提前恢复控件信号。
        appearance_widgets = [
            self.theme_combo,
            self.ui_scale_combo,
            self.ui_font_combo,
        ]
        if hasattr(self, "software_tree_scale_slider"):
            appearance_widgets.extend((
                self.software_tree_scale_slider,
                self.software_tree_scale_value_label,
            ))
        blockers = tuple(QSignalBlocker(widget) for widget in appearance_widgets)
        themes = self.config_manager.list_themes()
        self.theme_combo.clear()
        self.theme_combo.addItems(themes)

        theme_name = self.config.get("ui", "theme", fallback=self.config_manager.DEFAULT_THEME_LABEL)
        if theme_name in themes:
            self.theme_combo.setCurrentText(theme_name)
        else:
            self.theme_combo.setCurrentText(self.config_manager.DEFAULT_THEME_LABEL)

        ui_scale = UiScaleManager.clamp_global_scale(self.config.get("ui", "scale", fallback="96"))
        self.ui_scale_combo.setCurrentIndex(self.ui_scale_combo.findData(ui_scale))

        font_val = self.config.get("ui", "font", fallback="default")
        idx = self.ui_font_combo.findData(font_val)
        if idx >= 0:
            self.ui_font_combo.setCurrentIndex(idx)

        hotkey_enabled = self.config_manager.bool_value(self.config.get("launcher", "hotkey_enabled", fallback="true"))
        self.launcher_hotkey_enabled.setChecked(hotkey_enabled)
        self.launcher_hotkey_edit.setKeySequence(QKeySequence(self.config.get("launcher", "hotkey", fallback="Alt+Shift+F")))
        self.launcher_hotkey_edit.setEnabled(hotkey_enabled)
        self.launcher_resident_enabled.setChecked(self.config_manager.bool_value(self.config.get("launcher", "resident_enabled", fallback="true")))
        self.run_at_login_enabled.setChecked(self.config_manager.bool_value(self.config.get("runtime", "run_at_login", fallback="false")))
        self.auto_optimize_memory_enabled.setChecked(
            self.config_manager.bool_value(self.config.get("runtime", "auto_optimize_memory", fallback="true"))
        )
        close_action = self.config.get("runtime", "close_button_action", fallback="tray")
        close_action_index = self.close_button_action_combo.findData(close_action)
        self.close_button_action_combo.setCurrentIndex(close_action_index if close_action_index >= 0 else self.close_button_action_combo.findData("tray"))

        if self.feature_policy.allows(CAPABILITY_NETWORK_DOWNLOAD):
            self._load_download_values()
        if hasattr(self, "software_tree"):
            self._load_software_items_values()
        self._update_options_ctrl.load_values()
        if apply_appearance:
            self._appearance_ctrl.apply_theme_preview(theme_name)
        # blockers 到这里才释放；主题预览已明确由上一行执行，不需要控件信号再补一次。
        del blockers

    @suspend_software_autosave
    def _load_download_values(self):
        if not hasattr(self, "use_aria2"):
            return
        # 下载设置单独从 download.ini 读取，避免和全局主题/代理设置混在一个文件里。
        download = self.download_config["download"]
        aria2 = self.download_config["aria2"]
        aria2_rpc = self.download_config["aria2_rpc"]

        self.download_dir_input.setText(str(self.download_config_manager.normalized_download_dir(download.get("download_dir", ""))))
        self.use_aria2.setChecked(self.download_config_manager.bool_value(download.get("use_aria2", "true")))
        self.retry_times.setValue(download.getint("retry_times", fallback=3))
        self.retry_interval.setValue(download.getint("retry_interval", fallback=5))
        self.resume_download.setChecked(self.download_config_manager.bool_value(download.get("resume", "true")))
        self.auto_download_after_check.setChecked(
            self.download_config_manager.bool_value(download.get("auto_download_after_check", "true"))
        )

        self.aria2_path_input.setText(str(self.download_config_manager.resolve_path(aria2.get("aria2_path", ""))))
        self.gradual_file_allocation.setChecked(
            self.download_config_manager.bool_value(aria2.get("gradual_file_allocation", "false"))
        )
        self.max_concurrent_downloads.setValue(aria2.getint("max_concurrent_downloads", fallback=3))
        self.max_connection_per_server.setValue(aria2.getint("max_connection_per_server", fallback=8))
        self.split_count.setValue(aria2.getint("split", fallback=8))
        try:
            self.max_overall_download_limit_mbps.setValue(
                max(0.0, aria2.getfloat("max_overall_download_limit_mbps", fallback=0.0))
            )
        except ValueError:
            self.max_overall_download_limit_mbps.setValue(0.0)

        self.rpc_enabled.setChecked(self.download_config_manager.bool_value(aria2_rpc.get("enabled", "true")))
        self.rpc_host.setText(aria2_rpc.get("host", "127.0.0.1"))
        self.rpc_port.setValue(aria2_rpc.getint("port", fallback=6800))
        self.rpc_secret.setText(aria2_rpc.get("secret", ""))
        self.rpc_auto_start.setChecked(self.download_config_manager.bool_value(aria2_rpc.get("auto_start", "false")))
        self.rpc_shutdown_on_exit.setChecked(self.download_config_manager.bool_value(aria2_rpc.get("shutdown_on_exit", "true")))
        self._update_download_inputs()

    def _load_software_items_values(self):
        if not hasattr(self, "software_tree"):
            return
        tree_scale = self.software_items_manager.clamp_ui_scale(self.software_items_config.get("ui_scale", 100))
        self.software_tree_scale_slider.setValue(tree_scale)
        self.software_tree_scale_value_label.setValue(tree_scale)
        self.software_tree.load_items(self.software_items_config.get("items", []))
        self._appearance_ctrl.apply_software_tree_scale(tree_scale)
        self.software_items_dirty = False

    def _capture_edit_snapshot(self):
        """保存本次设置编辑会话的内存快照，供差异判断和取消恢复使用。"""
        self._edit_snapshot = self._edit_session.capture_snapshot()

    def _current_settings_source_signature(self):
        """返回当前设置相关配置文件的轻量变更标识。

        返回值：按固定顺序排列的 ``(路径, 修改时间, 文件大小)`` 元组。
        副作用：只读取文件元数据，不解析 JSON/INI，也不修改配置。
        调用限制：此标识只用于判断能否复用已在内存中的设置表单；文件内容被外部修改时
        必须让 ``prepare_for_open()`` 走完整重载，不能只依赖内存快照。
        """

        return self._edit_session.source_signature()

    def _refresh_open_baseline(self):
        """按当前内存配置更新本次设置会话的外观恢复基线。

        返回值：无。
        副作用：只更新取消设置时使用的内存基线，不读写文件、不刷新控件。
        调用限制：只能在成功保存、取消恢复或确认配置文件未变化后调用；导入尚未确认的
        临时配置不能调用，否则取消操作会错误保留临时外观。
        """

        baseline = self._edit_session.refresh_appearance_baseline()
        self.original_theme_name = baseline["theme"]
        self.original_ui_scale = baseline["ui_scale"]
        self.original_tree_scale = baseline["tree_scale"]
        self.original_font = baseline["font"]
        self.original_font_size = baseline["font_size"]

    def _config_changed(self, key, current):
        """判断指定配置域是否相对打开设置时发生变化。"""
        return current != self._edit_snapshot[key]

    @suspend_software_autosave
    def prepare_for_open(self):
        """在设置页面再次打开前，从磁盘建立新的原始状态快照并回显控件。

        参数：无。
        返回值：无。
        副作用：重新读取配置文件、刷新所有设置控件并恢复本次运行中最后选择的分类；不保存配置。
        调用限制：嵌入式设置页面每次进入前调用，独立窗口首次构造无需额外调用。
        """
        source_signature = self._current_settings_source_signature()
        if source_signature == self._settings_source_signature:
            # 取消会恢复快照，确定会更新当前内存配置；文件未变化时无需重建软件树、
            # 快捷网格或设置主题，直接建立新会话的外观恢复基线即可。
            self._refresh_open_baseline()
            self.restore_selected_category()
            return

        self.config = self.config_manager.load()
        self.feature_policy = FeaturePolicy.from_config(self.config)
        self.download_config = self.download_config_manager.load()
        self.software_items_config = self.software_items_manager.load()
        self.update_settings_config = self.update_settings_manager.load()
        self._refresh_open_baseline()
        self.scale_manager = UiScaleManager(self.original_ui_scale, self.original_font, self.original_font_size)
        self._load_values()
        if hasattr(self, "_quick_settings_grid"):
            self._quick_settings_grid.set_items(self._quick_settings_manager.get_items())
        if hasattr(self, "_command_items_grid"):
            self._command_items_grid.set_items(self._command_items_manager.get_items())
        self._shortcut_files_open_group_id = ""
        if hasattr(self, "_shortcut_files_grid"):
            from .settings_pages.shortcut_files_page import _refresh_grid
            _refresh_grid(self)
        self.restore_selected_category()
        self._capture_edit_snapshot()
        self._settings_source_signature = self._current_settings_source_signature()

    def _select_category(self, index, animate=True):
        """切换设置分类，并保存本次运行的当前分类索引。

        参数：index 是分类页在 pages 中的下标；animate 控制是否使用淡入淡出动画。
        返回值：无。
        副作用：修改右侧堆栈页和左侧按钮选中态，并更新内存中的分类记忆；不写配置文件。
        """
        if index != self._selected_category_index and hasattr(self, "_user_changes") and not self._user_changes.confirm():
            for button_index, button in enumerate(self.category_buttons):
                button.setChecked(button_index == self._selected_category_index)
            return
        if hasattr(self, "_software_autosave"):
            self._software_autosave.flush()
        if not 0 <= index < self.pages.count():
            index = 0
        self._ensure_category_page(index)
        from modules.ui_functions import UIFunctions
        target = self.pages.widget(index)
        if animate:
            UIFunctions.fade_switch_stack(self.pages, target)
        else:
            self.pages.setCurrentWidget(target)
        for button_index, button in enumerate(self.category_buttons):
            button.setChecked(button_index == index)
        self._selected_category_index = index
        self.button_panel.setVisible(index not in (0, 1, 2))

    def _ensure_category_page(self, index):
        """按需创建指定分类页，并在原堆栈位置替换轻量占位页。

        参数：index 是设置导航和堆栈共用的分类下标。
        返回值：无。
        副作用：首次访问延迟分类时创建其页面控件和数据网格；不保存配置。
        调用限制：构建器必须返回 QWidget，且不能改变既有页面顺序，否则导航下标会错位。
        """
        builder = self._lazy_category_builders.pop(index, None)
        if builder is None:
            return
        placeholder = self.pages.widget(index)
        page = builder(self)
        self.pages.removeWidget(placeholder)
        placeholder.deleteLater()
        self.pages.insertWidget(index, page)
        # 延迟页面可能在当前主题已经应用后才创建。再走一次公共图标刷新，保证嵌入模式
        # 和普通设置窗口都能覆盖到新加入的按钮。
        refresh_settings_tool_button_icons(self, "light" in str(self.theme_combo.currentText()).lower())
        if index == 2:
            self._load_download_values()
            self.use_aria2.toggled.connect(self._update_download_inputs)
            self.rpc_enabled.toggled.connect(self._update_download_inputs)
            self.gradual_file_allocation.toggled.connect(self._update_download_inputs)
            self.download_dir_button.clicked.connect(self._choose_download_dir)
            self.aria2_path_button.clicked.connect(self._choose_aria2_path)
        elif index == 3:
            self._connect_software_items_page_signals()
            self._load_software_items_values()
        elif index == 4:
            self._connect_update_page_signals()
            self._update_options_ctrl.load_values()
        if index in (1, 2) and hasattr(self, "_software_autosave"):
            self._software_autosave._connect_page(page, "proxy" if index == 1 else "download")

    def _connect_software_items_page_signals(self):
        """连接延迟创建的软件配置页专用信号。

        返回值：无。
        副作用：连接软件树、工具按钮和缩放控件；只在软件配置分类首次创建后调用一次。
        调用限制：不能放回 _connect_signals()，否则首屏会访问未创建控件，失去延迟加载效果。
        """

        self.software_add_folder_btn.clicked.connect(lambda: self.software_tree.add_folder())
        self.software_add_item_btn.clicked.connect(lambda: self.software_tree.add_software())
        self.software_delete_btn.clicked.connect(self.software_tree.delete_current)
        self.software_import_item_btn.clicked.connect(self._import_software_item_packages)
        self.software_open_scripts_btn.clicked.connect(self._open_user_scripts_dir)
        self.software_open_images_btn.clicked.connect(self._open_images_dir)
        self.software_export_btn.clicked.connect(self._export_software_items)
        self.software_import_btn.clicked.connect(self._import_software_items)
        self.software_help_btn.clicked.connect(lambda: show_script_help_dialog(self))
        self.software_tree_scale_slider.valueChanged.connect(self._appearance_ctrl.preview_software_tree_scale)
        self.software_tree_scale_value_label.valueChanged.connect(self.software_tree_scale_slider.setValue)

    def _connect_update_page_signals(self):
        """连接延迟创建的更新设置页专用信号。"""

        self.update_position_add_btn.clicked.connect(self._update_options_ctrl.add_position)
        self.update_position_rename_btn.clicked.connect(self._update_options_ctrl.rename_position)
        self.update_position_delete_btn.clicked.connect(self._update_options_ctrl.delete_position)
        self.update_position_default_btn.clicked.connect(self._update_options_ctrl.set_default_position)
        self.update_positions_list.itemChanged.connect(self._update_options_ctrl.on_item_changed)
        self.update_positions_list.customContextMenuRequested.connect(self._update_options_ctrl.show_menu)

    def restore_selected_category(self):
        """恢复本次运行中最后选择的设置分类。

        参数：无。
        返回值：无。
        副作用：更新右侧堆栈页和左侧分类按钮选中态；不会读写配置文件。
        调用限制：首次构造时索引为 0，因此软件重启后默认恢复“全局设置”。
        """
        self._select_category(self._selected_category_index, animate=False)

    def show_proxy_page(self):
        """定位代理设置分类，主机模式下保持不可用。"""
        if not self.feature_policy.allows(CAPABILITY_NETWORK_DOWNLOAD):
            return
        self._select_category(1)

    def show_download_page(self):
        # 给主窗口"下载设置"按钮调用。
        # 外部不直接操作 pages 下标，避免以后设置分类调整顺序时到处跟着改。
        if not self.feature_policy.allows(CAPABILITY_NETWORK_DOWNLOAD):
            return
        self._select_category(2)

    def _update_download_inputs(self):
        # aria2 关闭时只禁用 aria2 专属参数，下载目录和重试策略仍然可用，方便 Python 备用下载逻辑继续读取。
        aria2_enabled = self.use_aria2.isChecked()
        rpc_enabled = aria2_enabled and self.rpc_enabled.isChecked()
        low_disk_io_mode = self.gradual_file_allocation.isChecked()
        for widget in (
            self.aria2_path_input,
            self.aria2_path_button,
            self.resume_download,
            self.gradual_file_allocation,
            self.rpc_enabled,
        ):
            widget.setEnabled(aria2_enabled)

        # 兼容模式保留用户原有数值，关闭模式后可继续使用；任务、连接和分片由引擎强制为 1。
        # 总下载限速仍允许填写，运行时仅将它封顶为 3 MB/s，方便用户进一步降低磁盘写入压力。
        for widget in (
            self.max_concurrent_downloads,
            self.max_connection_per_server,
            self.split_count,
        ):
            widget.setEnabled(aria2_enabled and not low_disk_io_mode)
        self.max_overall_download_limit_mbps.setEnabled(aria2_enabled)
        self.gradual_file_allocation_hint.setVisible(aria2_enabled and low_disk_io_mode)

        for widget in (
            self.rpc_host,
            self.rpc_port,
            self.rpc_secret,
            self.rpc_auto_start,
            self.rpc_shutdown_on_exit,
        ):
            widget.setEnabled(rpc_enabled)

    def _choose_download_dir(self):
        # 用户选择的是基础目录；最终下载根目录始终追加 winbox下载。
        # 选择目录完成后立即保存。
        # 输入框为空时使用 WinBox 默认下载根目录，避免文件选择器跳到当前工作目录。
        start_dir = self.download_dir_input.text().strip() or str(self.download_config_manager.default_download_dir())
        directory = QFileDialog.getExistingDirectory(self, "选择下载位置", start_dir)
        if directory:
            self.download_dir_input.setText(
                str(self.download_config_manager.normalized_download_dir(directory))
            )
            self.download_dir_input.editingFinished.emit()

    def _choose_aria2_path(self):
        # aria2 默认随软件打包，但这里允许高级用户指定其他 aria2c.exe 位置。
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 aria2c.exe",
            self.aria2_path_input.text(),
            "aria2 程序 (aria2c.exe);;所有文件 (*.*)",
        )
        if file_path:
            self.aria2_path_input.setText(file_path)
            self.aria2_path_input.editingFinished.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and hasattr(self, "_user_changes"):
            self._user_changes.close_requested()
            event.accept()
            return
        # QDialog 默认会把 Enter 当成"点击确定"处理。
        # 参数输入框里按 Enter 时，提交当前输入值并保持窗口打开。
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            focus_widget = QApplication.focusWidget()
            if isinstance(focus_widget, QAbstractSpinBox):
                focus_widget.interpretText()
                event.accept()
                return
        super().keyPressEvent(event)

    def _open_user_scripts_dir(self):
        # 软件配置列表里提供快捷入口，方便用户先把脚本放到固定根目录。
        # 这里只打开目录，不自动复制、改名或覆盖用户脚本。
        self.software_items_manager.ensure_user_resource_docs()
        self._open_local_folder(self.software_items_manager.download_link_script_dir())

    def _open_images_dir(self):
        # 下载项图标必须从 images 根目录内选择，这里给用户一个直接打开目录的入口。
        self.software_items_manager.ensure_user_resource_docs()
        self._open_local_folder(self.software_items_manager.user_images_dir())

    def _open_local_folder(self, directory):
        from modules.platform_services.windows_shortcuts import open_folder_in_explorer
        open_folder_in_explorer(directory)

    def _track_import_resource_transaction(self, transaction):
        """登记一次已写入资源的导入事务，供确定或取消统一处理。

        参数：transaction 是 SharePackageResourceTransaction 实例。
        返回值：无。
        副作用：把事务加入本次设置编辑会话；不提交也不回滚资源。
        调用限制：调用方必须在其配置写入成功后再登记；写配置失败时应立即自行 rollback。
        """
        if transaction is not None:
            self._import_resource_transactions.append(transaction)

    def _commit_import_resource_transactions(self):
        """提交本次设置会话中所有导入资源，释放回滚备份。"""
        for transaction in self._import_resource_transactions:
            transaction.commit()
        self._import_resource_transactions.clear()

    def _rollback_import_resource_transactions(self):
        """取消设置时按相反顺序恢复被导入覆盖的资源。"""
        for transaction in reversed(self._import_resource_transactions):
            transaction.rollback()
        self._import_resource_transactions.clear()

    def _export_software_items(self):
        self.software_item_io.export_items(
            self,
            self.software_tree.export_items(),
            self.software_tree_scale_slider.value(),
        )

    def _export_quick_settings(self):
        """导出当前常用脚本列表及其图标、脚本和程序资源。"""
        config = self._quick_settings_manager.load()
        self.quick_settings_share_io.export_list(self, config.get("items", []), config)

    def _import_quick_settings(self):
        """按名称合并导入常用脚本列表，并登记资源回滚事务。"""
        ok, result = self.quick_settings_share_io.import_list(self)
        if not ok:
            return
        transaction = result["resource_transaction"]
        try:
            self._quick_settings_manager.save(result["config"])
        except OSError as error:
            transaction.rollback()
            self._show_message_dialog(self, "导入失败", f"无法保存合并后的常用脚本列表：{error}")
            return
        self._track_import_resource_transaction(transaction)
        self._quick_settings_grid.set_items(self._quick_settings_manager.get_items())

    def _import_quick_setting_item(self):
        """导入单个常用脚本预设并按名称合并。"""
        ok, result = self.quick_settings_share_io.import_item(self)
        if ok:
            transaction = result["resource_transaction"]
            try:
                config, _summary = self._quick_settings_manager.merge_imported_items(
                    self._quick_settings_manager.load(),
                    [result["item"]],
                )
                self._quick_settings_manager.save(config)
            except (OSError, ValueError) as error:
                transaction.rollback()
                self._show_message_dialog(self, "导入失败", f"无法保存合并后的常用脚本预设：{error}")
                return
            self._track_import_resource_transaction(transaction)
            self._quick_settings_grid.set_items(self._quick_settings_manager.get_items())

    def _export_quick_setting_item(self, item_data):
        """导出右键选中的单个常用脚本预设。"""
        self.quick_settings_share_io.export_item(self, item_data)

    def _export_command_items(self):
        """导出当前常用命令列表及其图标、脚本和 EXE 资源。"""
        config = self._command_items_manager.load()
        self.command_items_share_io.export_list(self, config.get("items", []), config)

    def _export_shortcut_files(self):
        """导出常用文件列表、分组和自定义图片图标，不复制目标资源。"""
        self.shortcut_files_share_io.export_list(self)

    def _import_shortcut_files(self):
        """导入常用文件预设后返回根网格，缺失目标会由网格提示。"""
        ok, result = self.shortcut_files_share_io.import_list(self)
        if not ok or result is None:
            return
        try:
            self.shortcut_files_manager.save(result["config"])
        except (OSError, TypeError, ValueError) as error:
            result["resource_transaction"].rollback()
            self._show_message_dialog(self, "导入失败", f"无法保存常用文件列表：{error}")
            return
        self._track_import_resource_transaction(result["resource_transaction"])
        self._shortcut_files_open_group_id = ""
        from .settings_pages.shortcut_files_page import _refresh_grid
        _refresh_grid(self)

    def _import_command_items(self):
        """导入常用命令列表并刷新设置页，取消时由快照恢复。"""
        ok, result = self.command_items_share_io.import_list(self)
        if not ok:
            return
        try:
            self._command_items_manager.save(result["config"])
        except (OSError, TypeError, ValueError) as error:
            result["resource_transaction"].rollback()
            self._show_message_dialog(self, "导入失败", f"常用命令列表包含无效条目：{error}")
            return
        self._track_import_resource_transaction(result["resource_transaction"])
        self._command_items_grid.set_items(self._command_items_manager.get_items())

    def _import_command_item(self):
        """导入单个常用命令预设并按名称合并。"""
        ok, result = self.command_items_share_io.import_item(self)
        if ok:
            transaction = result["resource_transaction"]
            try:
                config, _summary = self._command_items_manager.merge_imported_items(
                    self._command_items_manager.load(),
                    [result["item"]],
                )
                self._command_items_manager.save(config)
            except (OSError, ValueError) as error:
                transaction.rollback()
                self._show_message_dialog(self, "导入失败", f"无法保存合并后的常用命令预设：{error}")
                return
            self._track_import_resource_transaction(transaction)
            self._command_items_grid.set_items(self._command_items_manager.get_items())

    def _export_command_item(self, item_data):
        """导出右键选中的单个常用命令预设。"""
        self.command_items_share_io.export_item(self, item_data)

    def _import_software_items(self):
        ok, result = self.software_item_io.import_items(self, self.software_tree.export_items())
        if ok:
            self.software_tree.load_items(result["items"])
            self._track_import_resource_transaction(result.get("resource_transaction"))
            self.software_items_dirty = True

    def export_single_software_item(self, item_data):
        self.software_item_io.export_single_item(self, item_data)

    def _import_software_item_packages(self):
        if self.feature_policy.host_mode:
            return
        ok = self.software_item_io.import_item_packages(self, self.software_tree.add_imported_software)
        if ok:
            self.software_items_dirty = True

    def _export_software_settings(self):
        """导出软件设置（全局设置 + 下载设置 + 代理设置）为分享包。"""
        self.software_settings_share_io.export_settings(self)

    def _import_software_settings(self):
        """从分享包导入并合并软件设置。"""
        ok, result = self.software_settings_share_io.import_settings(self)
        if not ok or result is None:
            return
        # 导入并回显后，通过自动保存提交三份软件设置。
        self.config = result["settings_config"]
        self.download_config = result["download_config"]
        # 代理页和设置窗口共用同一管理器；导入后必须刷新其表单，
        # 否则"确定"会将页面缓存的旧配置重新写回磁盘。
        if hasattr(self, "_proxy_replace_imported_data"):
            self._proxy_replace_imported_data(result["proxy_config"])
        else:
            self.proxy_config_manager.from_dict(result["proxy_config"])
        # 导入的是内存配置，尚未点击“确定”写盘；必须立即建立对应缩放管理器，
        # 否则下拉框虽显示导入字体，主窗口和设置页仍会沿用旧运行时字体直到重启。
        imported_scale = UiScaleManager.clamp_global_scale(
            self.config.get("ui", "scale", fallback="96")
        )
        imported_font = self.config.get("ui", "font", fallback="default")
        imported_font_size = UiScaleManager.clamp_font_size(
            self.config.get("ui", "font_size", fallback="10")
        )
        self.scale_manager = UiScaleManager(imported_scale, imported_font, imported_font_size)
        self._load_values()
        # _load_values() 只更新设置页自身；通过信号让主窗口、已创建页面和快捷命令窗口同步预览。
        imported_theme = self.theme_combo.currentText()
        theme_path = self.config_manager.theme_path(imported_theme)
        self.themeChanged.emit(str(theme_path) if theme_path else "")
        self.uiAppearanceChanged.emit(imported_scale, imported_font, imported_font_size)
        if hasattr(self, "_software_autosave"):
            for domain in ("global", "download", "proxy"):
                self._software_autosave.save(domain, imported=True)

    def _export_user_config(self):
        """导出全部用户配置和关联资源为分享包。"""
        self.user_config_share_io.export_user_config(self)

    def _import_user_config(self):
        """从分享包导入并合并全部用户配置。"""
        ok, result = self.user_config_share_io.import_user_config(self)
        if not ok or result is None:
            return
        # 合并软件配置列表。软件树尚未创建时先保留数据，用户进入该分类后再加载。
        self.software_items_config["items"] = copy.deepcopy(result["software_items"])
        if hasattr(self, "software_tree"):
            self.software_tree.load_items(result["software_items"])
        self.software_items_dirty = True
        # 合并更新设置
        self.update_settings_config = result["update_settings"]
        # 合并常用脚本
        self._quick_settings_manager.save(result["quick_settings_config"])
        if hasattr(self, "_quick_settings_grid"):
            from .settings_pages.quick_settings_page import _load_quick_settings_data
            _load_quick_settings_data(self)
        # 合并快捷命令
        self._command_items_manager.save(result["command_items_config"])
        if hasattr(self, "_command_items_grid"):
            self._command_items_grid.set_items(self._command_items_manager.get_items())
        # 常用文件已由用户配置导入服务根据用户选择完成合并或替换。
        self._shortcut_files_manager.save(result["shortcut_files_config"])
        if hasattr(self, "_shortcut_files_grid"):
            from .settings_pages.shortcut_files_page import _refresh_grid
            self._shortcut_files_open_group_id = ""
            _refresh_grid(self)
        # 登记资源事务
        self._track_import_resource_transaction(result.get("resource_transaction"))

    def _create_desktop_shortcut(self):
        """在桌面创建 WinBox 快捷方式。"""
        from modules.platform_services.windows_shortcuts import create_winbox_shortcut
        result = create_winbox_shortcut()
        if result["exists"]:
            self._show_message_dialog(self, "提示", f"桌面已存在 WinBox 快捷方式：\n{result['path']}")
        elif result["success"]:
            self._show_message_dialog(self, "完成", f"已在桌面创建 WinBox 快捷方式：\n{result['path']}")
        else:
            self._show_message_dialog(self, "失败", result["error"] or "创建快捷方式失败，请手动检查权限或路径。")

    def _remove_startup_firewall_rules(self):
        """确认后在后台删除 WinBox 启动联网组件的持久防火墙规则。

        返回值：无。
        副作用：显示确认框；确认后请求 UAC 并删除当前 WinBox 组件规则。操作期间禁用
        按钮，完成消息通过 Qt 信号回到主线程显示，避免阻塞设置窗口。
        """

        message = (
            "将删除当前 WinBox 启动时为主程序、脚本宿主、aria2 和内置 curl 创建的出站放行规则。\n\n"
            "删除后这些组件可能无法联网。重启 WinBox 并同意管理员授权后，启动审计会重新创建规则。\n"
            "不会删除更新软件或手动添加的防火墙规则。"
        )
        with temporary_dialog(ConfirmDialog("删除 WinBox 防火墙规则", message, self, yes_text="删除规则", no_text="取消")) as dialog:
            confirmed = dialog.exec() == ConfirmDialog.Accepted
        if not confirmed:
            return
        self.remove_startup_firewall_rules_btn.setEnabled(False)
        self.remove_startup_firewall_rules_btn.setText("正在删除……")
        threading.Thread(
            target=self._remove_startup_firewall_rules_worker,
            daemon=True,
            name="WinBoxRemoveStartupFirewallRules",
        ).start()

    def _remove_startup_firewall_rules_worker(self):
        """在线程中执行防火墙删除，完成后只通过信号更新界面。

        返回值：无。
        副作用：调用平台层，可能显示 Windows UAC；不创建或修改 Qt 控件。
        """

        try:
            from .platform_services.startup_firewall import remove_startup_firewall_rules

            messages = remove_startup_firewall_rules()
            success = not any("失败" in str(message) for message in messages)
        except Exception as exc:
            messages = [f"防火墙规则删除失败：{exc}"]
            success = False
        self.startupFirewallRemovalFinished.emit(success, messages)

    def _on_startup_firewall_removal_finished(self, success, messages):
        """恢复删除按钮，并将后台删除结果显示给用户。

        参数：success 表示平台层是否完成；messages 是可读结果列表。
        返回值：无。
        副作用：修改按钮状态并显示项目统一风格消息弹窗。
        """

        self.remove_startup_firewall_rules_btn.setText("删除 WinBox 防火墙规则")
        self.remove_startup_firewall_rules_btn.setEnabled(True)
        text = "\n".join(str(message) for message in messages if str(message).strip())
        if success:
            self._show_message_dialog(self, "防火墙规则已处理", text or "未找到需要删除的 WinBox 防火墙规则。")
        else:
            self._show_message_dialog(self, "删除防火墙规则失败", text or "请检查管理员权限和 Windows 防火墙策略。")

    def show_software_script_in_explorer(self, item_data):
        # Windows 下用 explorer /select 精确选中获取下载链接脚本。
        # 其他系统先退化为打开脚本所在文件夹，避免把 Windows 专用行为散落到树控件里。
        script_text = str(item_data.get("script") or "").strip()
        if not script_text:
            self._show_message_dialog(self, "提示", "这个下载项还没有设置获取下载链接脚本。请先编辑下载项并选择脚本。")
            return
        script_path = self.software_items_manager.resolve_path(script_text)
        if not script_path.is_file():
            self._show_message_dialog(
                self,
                "提示",
                f"获取下载链接脚本不存在：\n{script_path}\n\n请检查脚本是否被移动、删除，或重新编辑下载项选择正确脚本。",
            )
            return
        if sys.platform.startswith("win"):
            subprocess.Popen(["explorer.exe", f"/select,{script_path}"])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(script_path.parent)))

    def _accept_settings(self, *, finish=True):
        # 只有点击“确定”才把当前窗口里的临时设置写入 settings.ini。
        self._appearance_ctrl.flush_pending_appearance()
        self.config["ui"]["theme"] = self.theme_combo.currentText()
        self.config["ui"]["scale"] = str(self._appearance_ctrl.current_scale())
        self.config["ui"]["font"] = self._appearance_ctrl.current_font_family()
        self.config["ui"]["font_size"] = str(self._appearance_ctrl.current_font_size())
        hotkey_enabled = self.launcher_hotkey_enabled.isChecked()
        hotkey_sequence = self.launcher_hotkey_edit.keySequence()
        if hotkey_enabled and (hotkey_sequence.count() != 1 or hotkey_sequence[0] == 0):
            self._show_message_dialog(self, "无法保存快捷键", "快捷命令弹窗快捷键必须是一组非空组合键，例如 Alt+Shift+F。")
            return
        if hotkey_enabled:
            self.config["launcher"]["hotkey"] = hotkey_sequence.toString(QKeySequence.PortableText)
        self.config["launcher"]["hotkey_enabled"] = str(hotkey_enabled).lower()
        self.config["launcher"]["resident_enabled"] = str(self.launcher_resident_enabled.isChecked()).lower()
        self.config["runtime"]["run_at_login"] = str(self.run_at_login_enabled.isChecked()).lower()
        self.config["runtime"]["auto_optimize_memory"] = str(self.auto_optimize_memory_enabled.isChecked()).lower()
        self.config["runtime"]["close_button_action"] = str(self.close_button_action_combo.currentData() or "tray")
        # 先比较树和缩放快照。没有改动时无需重复解析每个脚本、图标和更新路径，
        # 否则普通“确定”也会为所有软件做数百次文件系统访问并卡住主线程。
        current_software_items = (
            self.software_tree.export_items()
            if hasattr(self, "software_tree")
            else copy.deepcopy(self.software_items_config.get("items", []))
        )
        current_tree_scale = self.software_items_manager.clamp_ui_scale(
            self.software_tree_scale_slider.value()
            if hasattr(self, "software_tree_scale_slider")
            else self.software_items_config.get("ui_scale", 100)
        )
        snapshot_tree_scale = self.software_items_manager.clamp_ui_scale(
            self._edit_snapshot["software_items_config"].get("ui_scale", 100)
        )
        software_tree_changed = (
            current_software_items != self._edit_snapshot["software_items"]
            or current_tree_scale != snapshot_tree_scale
        )
        prepared_software_items = current_software_items
        if software_tree_changed:
            # 只有用户改动软件配置时才校验和标准化，收集全部错误一次报出。
            errors = collect_errors(
                current_software_items,
                self.software_items_manager,
                host_mode=self.feature_policy.host_mode,
            )
            if errors:
                visible_errors = errors[:8]
                dialog_text = "以下软件项存在问题，请修正后再保存：\n\n"
                dialog_text += "\n".join(f"• {err}" for err in visible_errors)
                if len(errors) > len(visible_errors):
                    dialog_text += f"\n\n还有 {len(errors) - len(visible_errors)} 个问题未显示，请先修正上面的项目后再保存。"
                self._show_message_dialog(self, "提示", dialog_text)
                return
            prepared_software_items = prepare_software_items_tree(
                current_software_items,
                self.software_items_manager,
                host_mode=self.feature_policy.host_mode,
            )
        # 代理设置页面若有未保存的编辑，先保存
        proxy_changed = False
        if self.feature_policy.allows(CAPABILITY_NETWORK_DOWNLOAD) and hasattr(self, "_proxy_save_fn"):
            try:
                proxy_changed = bool(self._proxy_save_fn())
            except (OSError, ValueError) as error:
                self._show_message_dialog(self, "无法保存代理", str(error))
                return
        # 按 section 细分全局设置变更，避免无关 section 触发信号和刷新。
        ui_changed = self.config["ui"] != self._edit_snapshot["config"]["ui"]
        launcher_changed = self.config["launcher"] != self._edit_snapshot["config"]["launcher"]
        runtime_changed = self.config["runtime"] != self._edit_snapshot["config"]["runtime"]
        global_changed = ui_changed or launcher_changed or runtime_changed
        if self.feature_policy.allows(CAPABILITY_NETWORK_DOWNLOAD):
            self._save_download_values(persist=False)
            download_changed = self._config_changed("download_config", self.download_config)
        else:
            download_changed = False
        software_changed = software_tree_changed
        if software_changed:
            self._save_software_items_values(prepared_software_items, persist=False)
        self._update_options_ctrl.save_values(persist=False)
        update_changed = self._config_changed("update_settings_config", self.update_settings_config)

        # 常用脚本/命令/快捷文件编辑时已直接写入文件，用 dirty 标记避免磁盘 reload + 深比较。
        quick_settings_changed = self._quick_settings_manager.is_dirty()
        command_items_changed = self._command_items_manager.is_dirty()
        shortcut_files_changed = self._shortcut_files_manager.is_dirty()

        # 只写有变化的配置文件，只发射需要的信号。
        hotkey_changed = (
            self.config["launcher"]["hotkey"]
            != self._edit_snapshot["config"].get("launcher", "hotkey", fallback="")
            or self.config["launcher"].get("hotkey_enabled", "true")
            != self._edit_snapshot["config"].get("launcher", "hotkey_enabled", fallback="true")
        )
        if global_changed:
            self.config_manager.save(self.config)
        if hotkey_changed:
            self.launcherHotkeyChanged.emit(self.config["launcher"]["hotkey"])
        if runtime_changed:
            self.runtimeSettingsChanged.emit()
        if download_changed:
            self.download_config_manager.save(self.download_config)
            self.downloadConfigChanged.emit()
        if software_changed:
            self.software_items_manager.save(self.software_items_config)
            self.softwareItemsChanged.emit()
        if update_changed:
            self.update_settings_manager.save(self.update_settings_config)
            self.updateOptionsChanged.emit()
        # 当前激活预设和地址都直接影响下载通道，任何预设变更都必须通知运行时刷新。
        if proxy_changed:
            self.proxyConfigChanged.emit()
        if quick_settings_changed:
            self.quickSettingsChanged.emit()
        if command_items_changed:
            self.commandItemsChanged.emit()
        if shortcut_files_changed:
            self.shortcutFilesChanged.emit()

        # 重置 dirty 标记，避免下次确定时误判。
        self._quick_settings_manager.clear_dirty()
        self._command_items_manager.clear_dirty()
        self._shortcut_files_manager.clear_dirty()

        # 外观控件编辑时已经通过预览信号更新主窗口，提交时只需写入配置，避免再次刷新整页。
        self._commit_import_resource_transactions()
        any_changed = global_changed or download_changed or software_changed or update_changed
        if any_changed or quick_settings_changed or command_items_changed or shortcut_files_changed:
            self._capture_edit_snapshot()
        # 本次保存已把内存状态变成下一次打开设置时的真实基线，更新文件签名后可避免
        # 下次进入又重复重建所有页面；外部程序后续改文件仍会因签名不同触发完整刷新。
        self._refresh_open_baseline()
        self._settings_source_signature = self._current_settings_source_signature()
        if finish:
            self.accept()
        else:
            self.accepted.emit()
        return True

    def _save_download_values(self, persist=True):
        if not hasattr(self, "use_aria2"):
            return
        # 下载模块配置写入独立 download.ini，后续下载队列和下载器都从这里读取。
        normalized_download_dir = self.download_config_manager.normalized_download_dir(
            self.download_dir_input.text().strip()
        )
        # 手动输入路径也必须遵循同一规则，并立即回显最终实际使用的位置。
        self.download_dir_input.setText(str(normalized_download_dir))
        self.download_config["download"]["download_dir"] = self.download_config_manager.portable_path(
            normalized_download_dir
        )
        self.download_config["download"]["use_aria2"] = str(self.use_aria2.isChecked()).lower()
        self.download_config["download"]["retry_times"] = str(self.retry_times.value())
        self.download_config["download"]["retry_interval"] = str(self.retry_interval.value())
        self.download_config["download"]["resume"] = str(self.resume_download.isChecked()).lower()
        self.download_config["download"]["auto_download_after_check"] = str(self.auto_download_after_check.isChecked()).lower()

        self.download_config["aria2"]["aria2_path"] = self.download_config_manager.portable_path(
            self.aria2_path_input.text().strip()
        )
        self.download_config["aria2"]["max_concurrent_downloads"] = str(self.max_concurrent_downloads.value())
        self.download_config["aria2"]["max_connection_per_server"] = str(self.max_connection_per_server.value())
        self.download_config["aria2"]["split"] = str(self.split_count.value())
        self.download_config["aria2"]["max_overall_download_limit_mbps"] = str(
            self.max_overall_download_limit_mbps.value()
        )
        self.download_config["aria2"]["gradual_file_allocation"] = str(
            self.gradual_file_allocation.isChecked()
        ).lower()
        self.download_config["aria2"]["session_file"] = self.download_config_manager.portable_path(
            self.download_config_manager.default_session_file()
        )

        self.download_config["aria2_rpc"]["enabled"] = str(self.rpc_enabled.isChecked()).lower()
        self.download_config["aria2_rpc"]["host"] = self.rpc_host.text().strip()
        self.download_config["aria2_rpc"]["port"] = str(self.rpc_port.value())
        self.download_config["aria2_rpc"]["secret"] = self.rpc_secret.text().strip()
        self.download_config["aria2_rpc"]["auto_start"] = str(self.rpc_auto_start.isChecked()).lower()
        self.download_config["aria2_rpc"]["shutdown_on_exit"] = str(self.rpc_shutdown_on_exit.isChecked()).lower()
        if persist:
            self.download_config_manager.save(self.download_config)

    def _save_software_items_values(self, prepared_items, persist=True):
        self.software_items_config["version"] = 1
        self.software_items_config["ui_scale"] = self.software_items_manager.clamp_ui_scale(
            self.software_tree_scale_slider.value()
        )
        self.software_items_config["items"] = prepared_items
        if persist:
            self.software_items_manager.save(self.software_items_config)
        self.software_items_dirty = False

    def reject(self):
        if hasattr(self, "_software_autosave"):
            self._software_autosave.flush()
        self._user_changes.discard()
        if hasattr(self, "_software_autosave"):
            self._software_autosave.discard_pending()

    @suspend_software_autosave
    def _reject_other_settings(self):
        # 软件设置已自动保存，取消仅恢复其他页的未确认修改。
        self._appearance_ctrl.discard_pending_appearance()
        self._rollback_import_resource_transactions()
        snapshot = self._edit_snapshot
        appearance_changed = (
            self.theme_combo.currentText() != snapshot["config"].get("ui", "theme", fallback="")
            or self._appearance_ctrl.current_scale() != UiScaleManager.clamp_global_scale(snapshot["config"].get("ui", "scale", fallback="100"))
            or self._appearance_ctrl.current_font_family() != snapshot["config"].get("ui", "font", fallback="default")
        )
        if self.feature_policy.allows(CAPABILITY_NETWORK_DOWNLOAD):
            self._save_download_values(persist=False)
            download_changed = self.download_config != snapshot["download_config"]
        else:
            download_changed = False
        self._update_options_ctrl.save_values(persist=False)
        update_changed = self.update_settings_config != snapshot["update_settings_config"]
        software_changed = (
            self.software_tree.export_items() != snapshot["software_items"]
            if hasattr(self, "software_tree")
            else False
        )
        tree_scale_changed = (
            hasattr(self, "software_tree_scale_slider")
            and self.software_tree_scale_slider.value()
            != self.software_items_manager.clamp_ui_scale(snapshot["software_items_config"].get("ui_scale", 100))
        )
        quick_settings_changed = self._quick_settings_manager.load() != snapshot["quick_settings_config"]
        command_items_changed = self._command_items_manager.load() != snapshot["command_items_config"]
        shortcut_files_changed = self._shortcut_files_manager.load() != snapshot["shortcut_files_config"]
        self.config = copy.deepcopy(snapshot["config"])
        self.download_config = copy.deepcopy(snapshot["download_config"])
        self.software_items_config = copy.deepcopy(snapshot["software_items_config"])
        self.update_settings_config = copy.deepcopy(snapshot["update_settings_config"])
        if (software_changed or tree_scale_changed) and hasattr(self, "software_tree"):
            self._load_software_items_values()
        if quick_settings_changed:
            restore_quick_settings(self, snapshot["quick_settings_config"])
        if command_items_changed:
            restore_command_items(self, snapshot["command_items_config"])
        if shortcut_files_changed:
            restore_shortcut_files(self, snapshot["shortcut_files_config"])
        theme_changed = self.theme_combo.currentText() != self.original_theme_name
        appearance_changed = (
            self._appearance_ctrl.current_scale() != self.original_ui_scale
            or self._appearance_ctrl.current_font_family() != self.original_font
            or self._appearance_ctrl.current_font_size() != self.original_font_size
        )
        if appearance_changed:
            self.scale_manager = UiScaleManager(self.original_ui_scale, self.original_font, self.original_font_size)
            self.scale_manager.apply_application_font(QApplication.instance())
            self.scale_manager.apply_runtime_settings()
        if appearance_changed or theme_changed:
            # 嵌入页会复用控件；取消不仅恢复主窗口，也必须恢复下次打开的选项和样式。
            self._load_values()
        if theme_changed:
            theme_path = self.config_manager.theme_path(self.original_theme_name)
            self.themeChanged.emit(str(theme_path) if theme_path else "")
        if appearance_changed:
            self.uiScaleChanged.emit(self.original_ui_scale)
            self.uiAppearanceChanged.emit(self.original_ui_scale, self.original_font, self.original_font_size)
        if download_changed:
            self._load_download_values()
        if update_changed:
            self._update_options_ctrl.load_values()
        if hasattr(self, "_proxy_discard_fn"):
            self._proxy_discard_fn()
        self._select_category(0, animate=False)
        # 取消会把直接写入的快捷配置恢复为快照，恢复后的文件时间已变化；同步签名让
        # 下一次打开能够复用已恢复的控件状态，而不是无意义地重建软件树。
        self._settings_source_signature = self._current_settings_source_signature()
        super().reject()
