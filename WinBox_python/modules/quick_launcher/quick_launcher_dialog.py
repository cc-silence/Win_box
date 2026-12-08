"""置顶快捷启动弹窗：常用命令和常用文件的只读入口。"""

import ctypes
from itertools import islice
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QEvent, QTimer, QPoint, QPropertyAnimation, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QButtonGroup, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QMenu, QScrollArea, QToolButton, QVBoxLayout, QWidget

from modules.command_services.command_executor import CommandExecutor
from modules.config_manager import BASE_DIR
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.common_widgets.grouped_launcher_grid import GroupedLauncherGrid, launcher_tile_metrics
from modules.app_settings import is_light_theme
from modules.config_services.command_items_manager import CommandItemsManager
from modules.config_services.shortcut_files_manager import ShortcutFilesManager
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.icon_utils import get_theme_icon
from modules.platform_services.file_icon_provider import FileIconProvider
from modules.common_widgets.common_dialogs import MessageDialog
from modules.shortcut_files.shortcut_file_executor import ShortcutFileExecutor
from modules.ui_scale_manager import UiScaleManager


class QuickLauncherDialog(FramelessDialog):
    """通过全局热键显示的图标快捷启动弹窗。

    参数：main_window 是 WinBox 主窗口。
    返回值：可长期复用的无边框 popup 对话框。
    副作用：读取命令和常用文件配置，点击项目会启动外部资源；不修改两类配置。
    调用限制：由主窗口和全局热键控制器长期持有，不能临时创建后立刻丢弃引用。
    """

    def __init__(self, runtime):
        """创建搜索、视口切换和只读图标网格。

        快捷窗口不能以主窗口作为 Qt 父窗口：Windows 会把 Tool 窗口视为主窗口的
        owner 窗口，热键激活快捷窗口时会连带把 WinBox 主窗口提到最前。这里保持
        独立顶层窗口，仍通过 main_window 属性访问配置、主题和主窗口显示入口。
        """
        super().__init__("快捷启动", None, translucent_background=True)
        self.runtime = runtime
        config = runtime.config_manager.load()
        self.scale_manager = UiScaleManager(config.getint("ui", "scale", fallback=100),
                                           config.get("ui", "font", fallback="default"))
        self.scale_manager.publish(self)
        self.command_manager = CommandItemsManager()
        self.file_manager = ShortcutFilesManager()
        self.file_icon_provider = FileIconProvider()
        self.current_view = "commands"
        self.current_group_id = ""
        self._opening_group_dialog = False
        self._group_dialog = None
        self._closing_group_dialog = False
        self._fading_out = False
        self._fade_animation = None
        self.setObjectName("quickLauncherDialog")
        # 不使用 Qt.Popup：打开文件组窗口时，Popup 会因暂时失去焦点自动关闭主窗口，
        # 导致组窗口关闭后无法返回原快捷窗口。这里改为 Qt.Tool，并由 focusOutEvent
        # 自己处理点击外部隐藏逻辑。
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool)
        self.setMinimumSize(self.scale_manager.px(760), self.scale_manager.px(480))
        self.resize(920, 640)
        self._build_ui()
        self._apply_brand_icon("默认主题")
        self._refresh_placeholder()
        self.reload_items()
        from modules.common_widgets.widget_event_filters import install_widget_event_filter
        install_widget_event_filter(QApplication.instance(), self, lambda widget: True)
        QGuiApplication.instance().applicationStateChanged.connect(self._on_application_state_changed)

    def _build_ui(self):
        """替换通用标题栏内容，创建搜索框、双视口按钮和仅图标网格。"""
        # 透明顶层窗口只保留一个可见表面，避免设置弹窗外壳、标题栏和内容区叠多层底色。
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.window_frame.setObjectName("quickLauncherSurface")
        self.close_btn.hide()
        self.title_label.hide()
        self.title_bar.setObjectName("quickLauncherHeader")
        self.title_bar.setFixedHeight(52)
        self.title_bar_layout.setContentsMargins(16, 0, 10, 0)
        self.title_button_box.hide()
        self.main_button = QToolButton(self.title_bar)
        self.main_button.setObjectName("quickLauncherMainButton")
        self.main_button.setIconSize(QSize(34, 34))
        self.main_button.setFixedSize(44, 44)
        self.main_button.setToolTip("显示 WinBox 主窗口")
        self.main_button.clicked.connect(self._show_main_window)
        self.search_surface = QFrame(self.title_bar)
        self.search_surface.setObjectName("quickLauncherSearchSurface")
        # 搜索框保持开始屏幕式的紧凑高度，不随 52px 顶栏被垂直拉伸。
        self.search_surface.setFixedHeight(36)
        search_layout = QHBoxLayout(self.search_surface)
        search_layout.setContentsMargins(8, 0, 8, 0)
        search_layout.setSpacing(6)
        self.search_icon = QToolButton(self.search_surface)
        self.search_icon.setObjectName("quickLauncherSearchIcon")
        self.search_icon.setEnabled(False)
        self.search_icon.setFixedSize(22, 22)
        self.search_icon.setIconSize(QSize(16, 16))
        self.search_edit = QLineEdit(self.search_surface)
        self.search_edit.setObjectName("quickLauncherSearch")
        self.search_edit.setPlaceholderText("搜索快捷命令或常用文件")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setToolTip("按名称、备注、文件路径或命令内容筛选当前快捷视口；Enter 不会执行项目。")
        search_layout.addWidget(self.search_icon)
        search_layout.addWidget(self.search_edit, 1)
        self.title_bar_layout.insertWidget(0, self.search_surface, 1, Qt.AlignVCenter)
        self.title_bar_layout.addWidget(self.main_button)
        self.content_layout.setContentsMargins(16, 0, 16, 14)
        self.content_layout.setSpacing(6)
        switcher = QFrame(self)
        switcher.setObjectName("quickLauncherViewNavigation")
        switcher_layout = QHBoxLayout(switcher)
        switcher_layout.setContentsMargins(0, 0, 0, 0)
        switcher_layout.setSpacing(6)
        self.command_view_button = QToolButton(switcher)
        self.command_view_button.setText("常用命令")
        self.command_view_button.setCheckable(True)
        self.command_view_button.setToolTip("显示已配置的常用命令。")
        self.files_view_button = QToolButton(switcher)
        self.files_view_button.setText("常用文件")
        self.files_view_button.setCheckable(True)
        self.files_view_button.setToolTip("显示已配置的常用文件、文件夹和分组。")
        self.back_button = QToolButton(switcher)
        self.back_button.setText("返回")
        self.back_button.setToolTip("返回常用文件根网格。")
        self.back_button.hide()
        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.command_view_button, 0)
        group.addButton(self.files_view_button, 1)
        self.command_view_button.setChecked(True)
        group.idClicked.connect(self._switch_view)
        self.back_button.clicked.connect(self._back_to_file_root)
        switcher_layout.addWidget(self.command_view_button)
        switcher_layout.addWidget(self.files_view_button)
        switcher_layout.addStretch(1)
        switcher_layout.addWidget(self.back_button)
        self.grid_scroll = QScrollArea(self)
        self.grid_scroll.setObjectName("quickLauncherGridScroll")
        self.grid_scroll.setWidgetResizable(True)
        self.grid_scroll.setFrameShape(QScrollArea.NoFrame)
        self.grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.grid_scroll.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self.grid_scroll, reserve_space=True))
        self.grid = GroupedLauncherGrid(
            self.grid_scroll,
            allow_external_drop=False,
            open_group_on_click=True,
            tile_metrics=launcher_tile_metrics(96, 96, 40, 30),
        )
        self.grid_scroll.setWidget(self.grid)
        self.grid._scroll_viewport = self.grid_scroll.viewport()
        self.grid_scroll.viewport().installEventFilter(self.grid)
        self.grid.item_clicked.connect(self._activate_current_item)
        self.grid.item_context_requested.connect(self._show_item_context_menu)
        self.grid.group_opened.connect(self._open_file_group)
        self.search_edit.textChanged.connect(self._refresh_view)
        self.content_layout.addWidget(switcher)
        self.content_layout.addWidget(self.grid_scroll, 1)
        scale = self.scale_manager
        scale.bind_metrics(self.title_bar, fixed_height=52)
        scale.bind_metrics(self.main_button, fixed_size=(44, 44), icon_size=34)
        scale.bind_metrics(self.search_surface, fixed_height=36)
        scale.bind_metrics(self.search_icon, fixed_size=(22, 22), icon_size=16)
        scale.bind_layout(self.title_bar_layout, margins=(16, 0, 10, 0))
        scale.bind_layout(search_layout, margins=(8, 0, 8, 0), spacing=6)
        scale.bind_layout(self.content_layout, margins=(16, 0, 16, 14), spacing=6)
        scale.bind_layout(switcher_layout, margins=(0, 0, 0, 0), spacing=6)

    def _refresh_placeholder(self):
        """读取当前快捷键并刷新搜索框提示文字，让用户知道如何打开此窗口和自定义配置。"""
        hotkey = ""
        try:
            config = self.runtime.config_manager.load()
            hotkey = config.get("launcher", "hotkey", fallback="")
        except Exception:
            pass
        if hotkey:
            self.search_edit.setPlaceholderText(
                f"搜索快捷命令或常用文件  ·  按 {hotkey} 打开此窗口，可在「设置」中自定义快捷命令"
            )
        else:
            self.search_edit.setPlaceholderText("搜索快捷命令或常用文件")

    def apply_theme(self, theme_name):
        """按主窗口主题名称读取弹窗 QSS，默认主题明确走深色版本。"""
        filename = "quick_launcher_light.qss" if is_light_theme(theme_name) else "quick_launcher_dark.qss"
        path = BASE_DIR / "themes" / filename
        try:
            stylesheet = path.read_text(encoding="utf-8")
            # 快捷命令是独立顶层窗口，不继承主窗口 QSS；单独按当前全局字体替换模板字体。
            main_window = getattr(self.runtime, "main_window", None)
            scale_manager = getattr(main_window, "scale_manager", None) or self.scale_manager
            self.scale_manager = scale_manager
            scale_manager.publish(self)
            scale_manager.apply_bound_metrics(self)
            self.setMinimumSize(scale_manager.px(760), scale_manager.px(480))
            stylesheet = scale_manager.scale_stylesheet(stylesheet)
            self.setStyleSheet(stylesheet)
            self.grid.refresh_scale()
            if self._group_dialog is not None:
                # 文件分组窗口使用快捷命令专用 surface 选择器，不能改用公共弹窗 QSS。
                scale_manager.publish(self._group_dialog)
                scale_manager.apply_bound_metrics(self._group_dialog)
                self._group_dialog.setStyleSheet(stylesheet)
                self._group_dialog.grid.refresh_scale()
        except OSError:
            self.setStyleSheet("")
        # QSS ::placeholder 在 PySide6 中不生效，且 setStyleSheet 会通过样式传播重置子控件 palette。
        # 用 QTimer.singleShot(0) 延迟到样式传播完成后，再用 QPalette 设置 placeholder 淡色。
        placeholder_color = QColor("#8a96a0") if is_light_theme(theme_name) else QColor("#5a6872")
        QTimer.singleShot(0, lambda c=placeholder_color: self._apply_placeholder_color(c))
        self._apply_brand_icon(theme_name)
        self.search_icon.setIcon(get_theme_icon(":/icons/images/icons/cil-search.png", is_light_theme(theme_name)))

    def _apply_placeholder_color(self, color):
        """延迟设置搜索框 placeholder 淡色，避免被样式传播覆盖。"""
        palette = self.search_edit.palette()
        palette.setColor(QPalette.PlaceholderText, color)
        self.search_edit.setPalette(palette)

    def _apply_brand_icon(self, theme_name):
        """复用主窗口左上角主题品牌图标，不使用任务栏彩色应用图标。"""
        logo_name = "WB_Cyan_40.png" if is_light_theme(theme_name) else "WB_Blue_40.png"
        logo_path = BASE_DIR / "images" / "images" / "WB_Logo" / logo_name
        self.main_button.setIcon(QIcon(str(logo_path)) if logo_path.is_file() else QIcon())

    def reload_items(self):
        """重新读取命令和常用文件配置，保留当前视口与搜索文本。"""
        self.command_items = self.command_manager.get_items()
        self.file_config = self.file_manager.load()
        self.file_items = self.file_manager.get_items(self.file_config)
        self.file_groups = self.file_manager.get_groups(self.file_config)
        if self.current_group_id and self.current_group_id not in self.file_groups:
            self.current_group_id = ""
        self._refresh_view()

    def toggle_visibility(self):
        """显示或隐藏弹窗；显示时重新读取配置并让搜索框获得焦点。"""
        if self.isVisible():
            self._fade_out()
            return
        self._cancel_fade_out()
        self._refresh_placeholder()
        self.setWindowOpacity(1.0)
        self.reload_items()
        self._move_to_current_screen_center()
        self.show()
        self._activate_only_dialog()
        self.search_edit.setFocus()

    def _activate_only_dialog(self):
        """用 Win32 API 仅激活弹窗自身 HWND，不连带拉起父窗口 MainWindow。

        Qt 的 activateWindow() 会沿父子链激活父窗口，导致主窗口也被拉到前台。
        直接调用 SetForegroundWindow 只作用于弹窗的原生句柄，避免此问题。
        """
        try:
            hwnd = int(self.winId())
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def _fade_out(self):
        """渐隐隐藏主快捷窗口，100ms 后真正 hide。避免瞬间消失的生硬感。"""
        if self._fading_out or not self.isVisible():
            return
        self._fading_out = True
        if self._fade_animation is None:
            self._fade_animation = QPropertyAnimation(self, b"windowOpacity", self)
            self._fade_animation.setDuration(100)
            self._fade_animation.setEndValue(0.0)
            self._fade_animation.setEasingCurve(QEasingCurve.OutCubic)
            self._fade_animation.finished.connect(self._finish_fade_out)
        self._fade_animation.setStartValue(self.windowOpacity())
        self._fade_animation.start()

    def _finish_fade_out(self):
        """渐隐结束后执行真正的 hide 并恢复透明度，供下次显示使用。"""
        self._fading_out = False
        self.setWindowOpacity(1.0)
        self.hide()

    def _cancel_fade_out(self):
        """取消正在进行的渐隐动画，恢复完全不透明状态。"""
        if self._fade_animation is not None:
            self._fade_animation.stop()
        self._fading_out = False

    def reject(self):
        """popup 关闭动作改为隐藏，保持热键和控制器引用继续有效。"""
        self.hide()

    def close_for_application_exit(self):
        """在 WinBox 退出前立即关闭快捷窗口及其文件组，不等待交互动画。"""
        self._cancel_fade_out()
        self._close_group_dialog_immediately()
        self.hide()

    def _close_group_dialog_immediately(self):
        """关闭当前文件组子窗口；主快捷窗口隐藏、销毁或退出时必须调用。"""
        if self._closing_group_dialog or self._group_dialog is None:
            return
        self._closing_group_dialog = True
        dialog = self._group_dialog
        self._group_dialog = None
        self._opening_group_dialog = False
        try:
            dialog.close_immediately()
        finally:
            self._closing_group_dialog = False

    def _switch_view(self, index):
        self.current_view = "commands" if index == 0 else "files"
        self.current_group_id = ""
        # clear() 本身会发出 textChanged，屏蔽后由下面统一刷新一次。
        was_blocked = self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(was_blocked)
        self._refresh_view()

    def _back_to_file_root(self):
        self.current_group_id = ""
        self._refresh_view()

    def _open_file_group(self, group_id):
        if self.current_view != "files" or self.search_edit.text().strip() or group_id not in self.file_groups:
            return
        group = self.file_groups[group_id]
        nodes = []
        for item_id in group.item_ids:
            item = self.file_items.get(item_id)
            if item is None:
                continue
            target = item.resolve_target_path()
            available = target.exists() and ((item.target_type == "folder" and target.is_dir()) or (item.target_type == "file" and target.is_file()))
            nodes.append({
                "id": item.id,
                "kind": "item",
                "name": item.name,
                "icon": self._file_icon(item),
                "tooltip": item.name + (f"\n{item.notes}" if item.notes else "") + f"\n{target}",
                "show_label": True,
                "draggable": False,
                "disabled": not available,
            })
        if self._group_dialog is not None:
            self._close_group_dialog_immediately()
        dialog = ShortcutFileGroupDialog(group.name, nodes, self)
        self._group_dialog = dialog
        self._opening_group_dialog = True
        dialog.item_activated.connect(self._activate_file_item)
        dialog.finished.connect(self._on_group_dialog_finished)
        dialog.move(self.frameGeometry().center() - dialog.rect().center())
        dialog.show_with_connected_transition(self.grid.tile_for_id(group_id))

    def _on_group_dialog_finished(self, _result):
        """组面板关闭后恢复主快捷窗口的正常外侧点击关闭行为。"""
        if self.sender() is self._group_dialog:
            self._opening_group_dialog = False
            self._group_dialog = None

    def _refresh_view(self):
        query = self.search_edit.text().strip().lower()
        self.back_button.setVisible(self.current_view == "files" and bool(self.current_group_id) and not query)
        nodes = self._command_nodes(query) if self.current_view == "commands" else self._file_nodes(query)
        self.grid.set_nodes(nodes)

    def _command_nodes(self, query):
        nodes = []
        for item in self.command_items:
            if item.is_separator:
                if not query:
                    nodes.append({"id": item.id, "kind": "separator", "name": item.name, "show_label": False, "draggable": False})
                continue
            haystack = "\n".join((item.name, item.notes, item.command_text)).lower()
            if query and query not in haystack:
                continue
            icon_path = item.resolve_icon_path()
            tooltip = item.name + (f"\n{item.notes}" if item.notes else "")
            if item.admin_required:
                tooltip += "\n需要管理员权限"
            nodes.append({"id": item.id, "kind": "item", "name": item.name, "icon": QIcon(str(icon_path)) if icon_path.is_file() else QIcon(), "tooltip": tooltip, "show_label": True, "draggable": False})
        return nodes

    def _file_nodes(self, query):
        nodes = []
        if query:
            item_ids = [item_id for item_id, item in self.file_items.items() if query in "\n".join((item.name, item.notes, str(item.resolve_target_path()))).lower()]
            order = item_ids
            group_lookup = {item_id: group.name for group in self.file_groups.values() for item_id in group.item_ids}
        elif self.current_group_id:
            order = self.file_groups[self.current_group_id].item_ids
            group_lookup = {}
        else:
            order = self.file_config.get("root_order", [])
            group_lookup = {}
        for node_id in order:
            if not query and not self.current_group_id and node_id in self.file_groups:
                group = self.file_groups[node_id]
                members = (self.file_items[item_id] for item_id in group.item_ids if item_id in self.file_items)
                nodes.append({"id": group.id, "kind": "group", "name": group.name, "preview_icons": [self._file_icon(item) for item in islice(members, 4)], "tooltip": f"{group.name}\n包含 {len(group.item_ids)} 个项目", "show_label": True, "draggable": False})
                continue
            item = self.file_items.get(node_id)
            if item is None:
                continue
            target = item.resolve_target_path()
            available = target.exists() and ((item.target_type == "folder" and target.is_dir()) or (item.target_type == "file" and target.is_file()))
            tooltip = item.name + (f"\n{item.notes}" if item.notes else "") + f"\n{target}"
            if node_id in group_lookup:
                tooltip += f"\n分组：{group_lookup[node_id]}"
            if not available:
                tooltip += "\n目标资源不可用：请在设置中重新选择路径。"
            nodes.append({"id": item.id, "kind": "item", "name": item.name, "icon": self._file_icon(item), "tooltip": tooltip, "show_label": True, "draggable": False, "disabled": not available})
        return nodes

    def _file_icon(self, item):
        custom = item.resolve_icon_path()
        return QIcon(str(custom)) if item.icon_path and custom.is_file() else self.file_icon_provider.icon_for_path(item.resolve_target_path())

    def _activate_current_item(self, item_id):
        if self.current_view == "commands":
            item = next((entry for entry in self.command_items if entry.id == item_id), None)
            if item is None:
                return
            self._activate_command_item(item)
            return
        self._activate_file_item(item_id)

    def _show_item_context_menu(self, item_id, global_pos):
        """为快捷命令显示临时操作菜单，不修改保存的命令权限设置。

        参数：item_id 是当前网格项 ID；global_pos 是鼠标右键的屏幕坐标。
        返回值：无。
        副作用：用户选择后会按 UAC 方式启动一次命令，但不会写入 command_items.json。
        """
        if self.current_view != "commands":
            return
        item = next((entry for entry in self.command_items if entry.id == item_id and not entry.is_separator), None)
        if item is None:
            return
        menu = QMenu(self)
        run_as_admin_action = menu.addAction("以管理员身份运行")
        try:
            selected_action = menu.exec(global_pos)
            if selected_action is run_as_admin_action:
                self._activate_command_item(item, admin_override=True)
        finally:
            menu.deleteLater()

    def _activate_command_item(self, item, admin_override=None):
        """隐藏快捷窗口后启动命令，并在需要时显示统一的失败提示。

        参数：item 是待启动的命令；admin_override 为 True 时只对本次请求 UAC。
        返回值：无。
        副作用：隐藏快捷窗口并可能启动外部系统入口；失败时显示主题一致的自定义弹窗。
        """
        self.hide()
        success, message = CommandExecutor.run(item, admin_override=admin_override)
        if not success:
            dialog = MessageDialog("启动快捷命令失败", message, self)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()

    def _activate_file_item(self, item_id):
        """隐藏快捷弹窗后打开一个常用文件或文件夹。"""
        item = self.file_items.get(item_id)
        if item is None:
            return
        self.hide()
        success, message = ShortcutFileExecutor.open_item(item)
        if not success:
            dialog = MessageDialog("打开常用文件失败", message, self)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()

    def focusOutEvent(self, event):
        """切换到其他应用时隐藏；打开组选择窗口期间保留主快捷窗口。"""
        if self._opening_group_dialog:
            event.accept()
            return
        active_modal = QApplication.activeModalWidget()
        if active_modal is None or not self.isAncestorOf(active_modal):
            self._fade_out()
        super().focusOutEvent(event)

    def hideEvent(self, event):
        """隐藏主快捷窗口时同步关闭文件组，避免留下无父入口的独立窗口。"""
        self._cancel_fade_out()
        self._close_group_dialog_immediately()
        super().hideEvent(event)

    def closeEvent(self, event):
        """销毁快捷窗口前同步关闭文件组，覆盖应用退出和父窗口销毁路径。"""
        self._close_group_dialog_immediately()
        super().closeEvent(event)

    def _on_application_state_changed(self, state):
        """应用切换到桌面或其他程序时隐藏快捷窗口及其文件组。"""
        if state != Qt.ApplicationActive and self.isVisible():
            self._fade_out()

    def event(self, event):
        """处理系统级失活事件，确保点击其他程序或桌面时不留下失焦的快捷窗口。"""
        if event.type() == QEvent.WindowDeactivate and self.isVisible() and not self._opening_group_dialog:
            self._fade_out()
        return super().event(event)

    def eventFilter(self, watched, event):
        """监听应用级鼠标按下，恢复快捷窗口点击外侧自动隐藏。"""
        if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            if self._group_dialog is not None:
                self._group_dialog._release_source_press()
        if self.isVisible() and event.type() == QEvent.MouseButtonPress:
            if QApplication.activeModalWidget() is not None:
                return super().eventFilter(watched, event)
            try:
                position = event.globalPosition().toPoint()
            except AttributeError:
                position = event.globalPos()
            if self._group_dialog is not None and self.frameGeometry().contains(position):
                if not self._group_dialog.frameGeometry().contains(position) and not self._group_dialog._transitioning:
                    self._group_dialog._begin_return_to_source()
                return super().eventFilter(watched, event)
            if not self.frameGeometry().contains(position):
                self._fade_out()
        return super().eventFilter(watched, event)

    def _show_main_window(self):
        self.hide()
        self.runtime.show_main_window()

    def _move_to_current_screen_center(self):
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        geometry = screen.availableGeometry()
        self.move(geometry.center() - self.rect().center())


class ConnectedTileOverlay(QLabel):
    """关联动画期间承载卡片或面板截图的不可交互顶层视觉副本。"""

    def __init__(self, pixmap, geometry, owner):
        """用分组卡片截图和全局坐标创建短生命周期的视觉副本。"""
        super().__init__(None)
        owner.destroyed.connect(self.deleteLater)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setPixmap(pixmap)
        self.setScaledContents(True)
        self.setGeometry(geometry)


class ShortcutFileGroupDialog(FramelessDialog):
    """快捷弹窗内文件组的独立选择窗口。

    参数：title 是文件组名称；nodes 是组内文件的只读展示节点；parent 是快捷弹窗。
    返回值：用户点击可用项目时通过 item_activated 发出项目 ID 并 accept。
    副作用：只显示组内项目，不修改分组、文件或快捷弹窗配置。
    """

    item_activated = Signal(str)

    def __init__(self, title, nodes, parent):
        """创建圆角分组窗口和方形图标选择网格。"""
        super().__init__(title, parent, translucent_background=True)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setObjectName("shortcutFileGroupDialog")
        scale = UiScaleManager.for_widget(self)
        self.setMinimumSize(scale.px(460), scale.px(320))
        self.resize(560, 420)
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.window_frame.setObjectName("quickLauncherGroupSurface")
        self.title_bar.setObjectName("quickLauncherGroupHeader")
        self._source_rect = None
        self._source_pixmap = QPixmap()
        self._selected_item_id = ""
        self._returning_to_source = False
        self._transitioning = False
        self._waiting_for_release = False
        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.timeout.connect(self._settle_transition)
        self._transition_overlays = []
        self._source_tile = None
        self.close_btn.hide()
        self.title_button_box.hide()
        self.size_grip.hide()
        for grip in self._all_grips():
            grip.hide()
        # 文件组只是临时选择面板，不需要像设置弹窗一样拖动或调整位置。
        self.title_bar.mousePressEvent = lambda event: event.ignore()
        self.title_bar.mouseMoveEvent = lambda event: event.ignore()
        self.content_layout.setContentsMargins(14, 6, 14, 14)
        self.content_layout.setSpacing(0)
        self.button_layout.setContentsMargins(0, 0, 0, 0)
        self.grid_scroll = QScrollArea(self)
        self.grid_scroll.setObjectName("quickLauncherGridScroll")
        self.grid_scroll.setWidgetResizable(True)
        self.grid_scroll.setFrameShape(QScrollArea.NoFrame)
        self.grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.grid_scroll.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self.grid_scroll, reserve_space=True))
        self.grid = GroupedLauncherGrid(
            self.grid_scroll,
            allow_external_drop=False,
            tile_metrics=launcher_tile_metrics(104, 112, 44, 42),
        )
        self.grid_scroll.setWidget(self.grid)
        self.grid._scroll_viewport = self.grid_scroll.viewport()
        self.grid_scroll.viewport().installEventFilter(self.grid)
        self.grid.set_nodes(nodes)
        self.grid.item_clicked.connect(self._choose_item)
        self.content_layout.addWidget(self.grid_scroll, 1)
        scale.bind_layout(self.content_layout, margins=(14, 6, 14, 14), spacing=0)

    def show_with_connected_transition(self, source_tile):
        """显示组面板，先瞬间压缩蓄力，鼠标松开后弹出面板。

        Phase 1：源卡片瞬间缩小到80%保持可见，鼠标按住期间一直维持压缩状态。
        Phase 2：鼠标松开后，压缩截图原位淡出，面板从压缩位置弹出到目标位置。
        展开完成后保持 _transitioning 冷却 200ms，避免 show() 排队的焦点事件误触发收回。
        """
        if source_tile is None:
            self.show()
            return
        self._source_rect = QRect(source_tile.mapToGlobal(QPoint(0, 0)), source_tile.size())
        self._source_pixmap = source_tile.grab()
        self._source_tile = source_tile
        # 用透明效果隐藏来源卡片，保留网格占位不跳动。
        effect = QGraphicsOpacityEffect(source_tile)
        effect.setOpacity(0.0)
        source_tile.setGraphicsEffect(effect)
        source_tile.setEnabled(False)
        self.setWindowOpacity(0.0)
        self._transitioning = True
        self.show()
        # Phase 1：瞬间压缩 overlay — 源卡片截图缩小到80%，居中于原始位置。
        self._compressed_rect = self._centered_scaled_rect(self._source_rect, 0.80)
        compress_overlay = ConnectedTileOverlay(self._source_pixmap, self._compressed_rect, self)
        compress_overlay.setWindowOpacity(1.0)
        compress_overlay.show()
        self._transition_overlays.append(compress_overlay)
        # 松开事件由父快捷窗口已有的控件过滤器转发，无需每帧查询鼠标状态。
        self._waiting_for_release = bool(QGuiApplication.mouseButtons() & Qt.LeftButton)
        if not self._waiting_for_release:
            self._start_pop_out()

    def _release_source_press(self):
        """收到左键松开时只展开一次；关闭面板会取消等待。"""
        if self._waiting_for_release:
            self._waiting_for_release = False
            self._start_pop_out()

    def _start_pop_out(self):
        """压缩结束后启动面板弹出动画：压缩截图淡出 + 面板内容从压缩位置弹出。"""
        target_rect = self._surface_global_rect()
        panel_pixmap = self.window_frame.grab()
        # 取出并清除旧的压缩 overlay，避免 _clear_transition_overlays 误删新 overlay。
        old_overlays = list(self._transition_overlays)
        self._transition_overlays.clear()
        # 压缩截图原位淡出（150ms），文字自然消失。
        for overlay in old_overlays:
            fade_overlay = ConnectedTileOverlay(overlay.pixmap(), self._compressed_rect, self)
            fade_overlay.setWindowOpacity(1.0)
            fade_overlay.show()
            self._transition_overlays.append(fade_overlay)
            opacity_anim = QPropertyAnimation(fade_overlay, b"windowOpacity", fade_overlay)
            opacity_anim.setDuration(150)
            opacity_anim.setStartValue(1.0)
            opacity_anim.setEndValue(0.0)
            opacity_anim.setEasingCurve(QEasingCurve.OutCubic)
            fade_overlay._opacity_animation = opacity_anim
            opacity_anim.start()
            overlay.hide()
            overlay.deleteLater()
        # 面板内容从压缩位置弹出到目标位置（150ms, OutBack 轻微过冲）。
        self._animate_overlay(
            panel_pixmap, self._compressed_rect, target_rect,
            0.0, 1.0, 150, self._finish_expand,
            geometry_easing=QEasingCurve.OutCubic, opacity_easing=QEasingCurve.OutCubic,
        )

    @staticmethod
    def _centered_scaled_rect(rect, scale):
        """返回以 rect 中心为锚点、按 scale 缩放后的新 QRect。"""
        w = int(rect.width() * scale)
        h = int(rect.height() * scale)
        cx = rect.center().x()
        cy = rect.center().y()
        return QRect(cx - w // 2, cy - h // 2, w, h)

    def _surface_global_rect(self):
        """返回实际可见组面板的全局坐标，避免透明边缘参与展开动画。"""
        return QRect(self.window_frame.mapToGlobal(QPoint(0, 0)), self.window_frame.size())

    def _animate_overlay(self, pixmap, start_rect, end_rect, start_opacity, end_opacity, duration, finished=None, geometry_easing=QEasingCurve.OutCubic, opacity_easing=QEasingCurve.OutCubic):
        """把一张视觉截图按给定坐标和透明度过渡，并在完成时调用回调。"""
        overlay = ConnectedTileOverlay(pixmap, start_rect, self)
        self._transition_overlays.append(overlay)
        overlay.setWindowOpacity(start_opacity)
        overlay.show()
        geometry_animation = QPropertyAnimation(overlay, b"geometry", overlay)
        geometry_animation.setDuration(duration)
        geometry_animation.setStartValue(start_rect)
        geometry_animation.setEndValue(end_rect)
        geometry_animation.setEasingCurve(geometry_easing)
        opacity_animation = QPropertyAnimation(overlay, b"windowOpacity", overlay)
        opacity_animation.setDuration(duration)
        opacity_animation.setStartValue(start_opacity)
        opacity_animation.setEndValue(end_opacity)
        opacity_animation.setEasingCurve(opacity_easing)
        if finished is not None:
            geometry_animation.finished.connect(finished)
        # 动画对象挂在视觉副本上，且副本由窗口列表持有，避免 Python 提前回收。
        overlay._geometry_animation = geometry_animation
        overlay._opacity_animation = opacity_animation
        geometry_animation.start()
        opacity_animation.start()

    def _clear_transition_overlays(self):
        """停止并释放所有关联动画视觉副本，避免顶层透明窗口残留。"""
        self._waiting_for_release = False
        self._settle_timer.stop()
        for overlay in self._transition_overlays:
            if hasattr(overlay, "_geometry_animation"):
                overlay._geometry_animation.stop()
            if hasattr(overlay, "_opacity_animation"):
                overlay._opacity_animation.stop()
            overlay.hide()
            overlay.deleteLater()
        self._transition_overlays.clear()

    def _finish_expand(self):
        """面板截图完全接管后显示真实组窗口。

        展开完成后不立即解除 _transitioning，而是启动 250ms 冷却。
        show() 在真实 Windows 桌面上会排队焦点事件，这些事件可能在动画结束后
        才被处理；保持过渡标记可避免它们误触发收回。
        """
        self._clear_transition_overlays()
        self.setWindowOpacity(1.0)
        self._settle_timer.start(200)

    def _settle_transition(self):
        """冷却结束后解除过渡标记，允许正常的焦点关闭行为恢复。"""
        self._transitioning = False

    def _restore_source_tile(self):
        """恢复来源分组卡片的透明效果和交互能力。"""
        if self._source_tile is None:
            return
        try:
            self._source_tile.setGraphicsEffect(None)
            self._source_tile.setEnabled(True)
        except RuntimeError:
            pass
        self._source_tile = None

    def close_immediately(self):
        """停止关联动画并立即关闭，用于主窗口隐藏或 WinBox 退出等非交互场景。"""
        self._clear_transition_overlays()
        self._selected_item_id = ""
        self._restore_source_tile()
        self.setWindowOpacity(1.0)
        self.reject()

    def done(self, result):
        """所有关闭入口统一释放截图、过渡窗口和延迟回调。"""
        self._clear_transition_overlays()
        self._restore_source_tile()
        self._source_pixmap = QPixmap()
        self._transitioning = False
        super().done(result)

    def _begin_return_to_source(self):
        """关闭组面板时把面板截图缩回来源分组卡片，用 InCubic 加速产生"吸入"感。"""
        if self._returning_to_source:
            return
        if self._source_rect is None or self._source_pixmap.isNull():
            self._finish_return_to_source()
            return
        self._returning_to_source = True
        self._clear_transition_overlays()
        source_surface = self._surface_global_rect()
        surface_pixmap = self.window_frame.grab()
        self.setWindowOpacity(0.0)
        self._animate_overlay(surface_pixmap, source_surface, self._source_rect, 1.0, 0.0, 180, self._finish_return_to_source, geometry_easing=QEasingCurve.InCubic, opacity_easing=QEasingCurve.InCubic)

    def _finish_return_to_source(self):
        """关联动画完成后才发出选择结果并关闭临时组面板。"""
        selected_item_id = self._selected_item_id
        self._selected_item_id = ""
        self._clear_transition_overlays()
        self._restore_source_tile()
        self.setWindowOpacity(1.0)
        self._transitioning = False
        self.accept()
        if selected_item_id:
            self.item_activated.emit(selected_item_id)

    def _choose_item(self, item_id):
        """记录选择项目；关联动画结束后由父快捷窗口打开对应资源。"""
        self._selected_item_id = item_id
        self._begin_return_to_source()

    def focusOutEvent(self, event):
        """仅在用户真正切到下层窗口或其他程序时关闭组面板，避免误吃打开分组的鼠标事件。"""
        if self.isVisible() and not self._returning_to_source and not self._transitioning:
            self._begin_return_to_source()
        super().focusOutEvent(event)
