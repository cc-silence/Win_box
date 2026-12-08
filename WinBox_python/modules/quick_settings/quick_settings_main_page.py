"""主窗口堆栈中的“常用脚本”页面。

主要作用：读取设置页保存的常用脚本项目，按布局档位展示按钮并执行目标文件。
输入参数：parent 是主窗口堆栈页面的父控件；项目数据来自 quick_settings.json。
返回值：QuickSettingsMainPage 页面控件。
副作用：点击按钮会启动 BAT、HTA 或 EXE；切换布局档位会保存显示配置。
调用限制：本页面不提供编辑、删除、排序和资源选择，配置管理统一在设置页完成。
"""

from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLabel, QFrame, QGridLayout, QHBoxLayout, QScrollArea, QToolButton, QVBoxLayout, QWidget

from modules.config_manager import BASE_DIR, resolve_portable_path
from modules.config_services.quick_settings_manager import (
    ICON_SIZE_STEPS,
    QuickSettingsItem,
    QuickSettingsManager,
    icon_size_layout,
)
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.common_widgets.common_dialogs import MessageDialog
from modules.common_widgets.grouped_launcher_grid import GroupedLauncherTile, launcher_tile_metrics
from modules.quick_settings.quick_settings_executor import QuickSettingsExecutor
from modules.quick_settings.quick_settings_confirmation_dialog import confirm_script_run
from modules.quick_settings.quick_settings_icon_size_selector import IconSizeSelector
from modules.quick_settings.quick_settings_resource_service import DEFAULT_QUICK_SETTINGS_ICON_PATH
from modules.icon_utils import generate_dark_icon_file
from modules.main_pages.base_page_styles import dark_base_page_stylesheet, light_base_page_stylesheet
from modules.ui_layout import apply_page_content_margins
from modules.ui_scale_manager import UiScaleManager


def _icon_from_path(icon_path):
    """把可移植图标路径解析为 QIcon；资源缺失时返回空图标。"""
    path = resolve_portable_path(icon_path)
    return QIcon(str(path)) if path.is_file() else QIcon()


class QuickSettingsButton(GroupedLauncherTile):
    """主界面中的单个常用脚本执行按钮。

    外框尺寸由当前图标档位固定，图标和文字各占独立区域。文字使用 QLabel
    自动换行，避免 QToolButton 的单行文本把不同项目撑成不一致的视觉高度。
    """

    def __init__(self, item: QuickSettingsItem, layout_config, parent=None):
        self.item = item
        self._launch_pending = False
        self.layout_config = layout_config
        icon_path = self.item.icon_path or str(DEFAULT_QUICK_SETTINGS_ICON_PATH)
        tooltip = (self.item.notes or "").strip() or self.item.name
        if self.item.admin_required:
            tooltip = f"{tooltip}\n需要管理员权限"
        node = {
            "id": self.item.id,
            "kind": "item",
            "name": self.item.name,
            "icon": _icon_from_path(icon_path),
            "tooltip": tooltip,
            "draggable": False,
            "metrics": launcher_tile_metrics(
                self.layout_config["button_width"],
                self.layout_config["button_height"],
                self.layout_config["icon_size"],
                36,
            ),
            "object_name": "quickSettingsButton",
            "icon_object_name": "quickSettingsButtonIcon",
            "label_object_name": "quickSettingsButtonLabel",
        }
        super().__init__(node, parent)
        self.clicked.connect(lambda _kind, _item_id: self._run_target())

    def _run_target(self):
        """执行当前配置的目标文件，失败时显示可定位的错误提示。"""
        if self._launch_pending:
            return
        self._launch_pending = True
        try:
            if not confirm_script_run(self.item, self.window()):
                return
            success, message = QuickSettingsExecutor.run(self.item)
            if not success:
                dialog = MessageDialog("启动常用脚本失败", message, self.window())
                try:
                    dialog.exec()
                finally:
                    dialog.deleteLater()
        finally:
            self._launch_pending = False


class QuickSettingsSeparator(QFrame):
    """主界面中的整行常用脚本分隔符。

    有名称时名称靠左、横线从名称右侧延伸；名称为空时只显示整行横线。
    该控件只负责展示，不响应脚本执行或配置修改。
    """

    def __init__(self, item: QuickSettingsItem, parent=None):
        super().__init__(parent)
        self.setObjectName("quickSettingsMainSeparator")
        self.setMinimumHeight(UiScaleManager.for_widget(self).px(34))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(8)

        if item.name:
            label = QLabel(item.name, self)
            label.setObjectName("quickSettingsMainSeparatorLabel")
            label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            layout.addWidget(label, 0)

        line = QFrame(self)
        line.setObjectName("quickSettingsMainSeparatorLine")
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Plain)
        layout.addWidget(line, 1)


class QuickSettingsMainPage(QWidget):
    """与软件下载、软件更新同级的常用脚本堆栈页面。"""

    def __init__(self, parent=None, scale_manager=None):
        super().__init__(parent)
        self.setObjectName("quickSettingsMainPage")
        self.scale_manager = scale_manager
        self.manager = QuickSettingsManager()
        self._icon_size = self.manager.get_icon_size()
        self._applied_style_key = None
        self._sidebar_resizing = False
        self._layout_refresh_pending = False
        self._rendered_layout_key = None
        self._rendered_separators = ()
        self._setup_ui()
        self._refresh_grid()

    def _setup_ui(self):
        """创建页面标题、布局选择器和常用脚本网格。"""
        main_layout = QVBoxLayout(self)
        apply_page_content_margins(main_layout)
        main_layout.setSpacing(8)

        self.grid_scroll = QScrollArea(self)
        self.grid_scroll.setObjectName("quickSettingsScrollArea")
        self.grid_scroll.setWidgetResizable(True)
        self.grid_scroll.setFrameShape(QFrame.NoFrame)
        self.grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.grid_scroll.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self.grid_scroll))
        self.grid_widget = QWidget(self.grid_scroll)
        self.grid_layout = QGridLayout(self.grid_widget)
        # 外层已统一使用设置页内容边距，网格内部不再重复叠加留白。
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        # 参照 Windows 开始菜单，从左上角开始排列；空余空间留在右侧，而不是拉开按钮间距。
        self.grid_layout.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.grid_scroll.setWidget(self.grid_widget)
        main_layout.addWidget(self.grid_scroll, 1)
        self.grid_scroll.viewport().installEventFilter(self)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(0)
        self.icon_size_selector = IconSizeSelector(ICON_SIZE_STEPS, self._icon_size, self)
        footer.addWidget(self.icon_size_selector, 0, Qt.AlignLeft | Qt.AlignBottom)
        footer.addStretch(1)
        main_layout.addLayout(footer)
        self.icon_size_selector.selected.connect(self._select_icon_size)

    def set_light_theme(self, enabled, force=False):
        """刷新主页面明暗主题样式；force 用于主题切换后重套已有控件。"""
        enabled = bool(enabled)
        scale = self.scale_manager
        style_key = (
            enabled,
            getattr(scale, "global_scale", None),
            getattr(scale, "font_family", None),
            getattr(scale, "font_size", None),
        )
        self.setProperty("lightTheme", enabled)
        if self._applied_style_key == style_key and not force:
            self.icon_size_selector.set_light_theme(enabled)
            return
        if enabled:
            arrow_path = generate_dark_icon_file(
                ":/icons/images/icons/cil-arrow-bottom.png",
                BASE_DIR / "images" / "icons" / "dark",
            )
            arrow_url = str(Path(arrow_path).resolve()).replace("\\", "/")
            stylesheet = light_base_page_stylesheet(arrow_url, self.scale_manager)
        else:
            stylesheet = dark_base_page_stylesheet(self.scale_manager)
        self.setStyleSheet(stylesheet)
        self._applied_style_key = style_key
        self.icon_size_selector.set_light_theme(enabled)

    def apply_scale(self):
        """按主窗口缩放比例刷新布局；项目档位仍由用户选择控制。"""
        self.set_light_theme(bool(self.property("lightTheme")))
        self._refresh_grid()

    def reload_items(self):
        """重新读取常用脚本配置并刷新主界面。

        设置窗口点击“确定”后由主窗口调用；只更新快捷设置项目显示，
        不改变当前图标尺寸和页面切换状态。
        """
        self._refresh_grid(force=True)

    def _refresh_grid(self, force=False):
        """按当前档位重新排列按钮；不修改项目顺序和项目数据。"""
        if self._sidebar_resizing and not force:
            # 侧栏宽度动画每帧都会触发 resizeEvent；此时重建所有按钮会严重卡顿。
            self._layout_refresh_pending = True
            return

        config = icon_size_layout(self._icon_size)
        scale = self.scale_manager or UiScaleManager()
        columns = self._columns_for_size(config)
        layout_key = (columns, self._icon_size, scale.global_scale, scale.font_family)
        margins = self.grid_layout.contentsMargins()
        separator_width = max(1, self.grid_scroll.viewport().width() - margins.left() - margins.right())
        if not force and self._rendered_layout_key == layout_key:
            # 同一列数内改变窗口宽度时，分组横线也必须铺满当前视口。
            for separator in self._rendered_separators:
                if separator.width() != separator_width:
                    separator.setFixedWidth(separator_width)
            self._layout_refresh_pending = False
            return
        reuse = (not force and self._rendered_layout_key is not None
                 and self._rendered_layout_key[1:] == layout_key[1:])
        reusable_widgets = []
        items = self._rendered_items if reuse else tuple(self.manager.get_items())

        while self.grid_layout.count():
            layout_item = self.grid_layout.takeAt(0)
            widget = layout_item.widget()
            if widget:
                if reuse:
                    reusable_widgets.append(widget)
                else:
                    widget.hide()
                    widget.setParent(None)
                    widget.deleteLater()

        self.grid_layout.setHorizontalSpacing(scale.px(config["spacing"]))
        self.grid_layout.setVerticalSpacing(scale.px(config["spacing"]))
        row = 0
        col = 0
        separators = []
        for index, item in enumerate(items):
            if item.is_separator:
                if col:
                    row += 1
                    col = 0
                separator = reusable_widgets[index] if reuse else QuickSettingsSeparator(item, self.grid_widget)
                # 分隔符是页面分组边界，始终按完整视口宽度显示，不受快捷按钮列数影响。
                separator.setFixedWidth(separator_width)
                separators.append(separator)
                self.grid_layout.addWidget(separator, row, 0, 1, columns)
                row += 1
                continue

            button = reusable_widgets[index] if reuse else QuickSettingsButton(item, config, self.grid_widget)
            self.grid_layout.addWidget(button, row, col)
            col += 1
            if col >= columns:
                row += 1
                col = 0
        self._rendered_items = items
        self._rendered_separators = tuple(separators)
        self._rendered_layout_key = layout_key
        self._layout_refresh_pending = False

    def set_sidebar_resizing(self, active):
        """控制侧栏动画期间的网格重建。

        参数 active 表示侧栏宽度是否正在动画。动画中只记录待刷新状态，结束后才按最终
        viewport 宽度重建一次，避免每个动画帧删除并创建全部常用脚本按钮。
        """
        active = bool(active)
        if self._sidebar_resizing == active:
            return
        self._sidebar_resizing = active
        if not active:
            self._refresh_grid()

    def eventFilter(self, watched, event):
        """viewport 尺寸变化后重新计算列数，避免首次显示时误判为单列。"""
        if watched is self.grid_scroll.viewport() and event.type() == QEvent.Resize:
            self._refresh_grid()
        return super().eventFilter(watched, event)

    def _columns_for_size(self, config):
        """根据当前 viewport 宽度计算列数，按钮尺寸变化时保持左上紧凑排列。"""
        # 左右各 4px 的网格边距与列间距共同计入一个按钮单元，不能再额外扣除 8px，
        # 否则刚好能放下下一列时仍会提前换行，右侧会留下一个按钮宽度的空白。
        available = max(1, self.grid_scroll.viewport().width())
        scale = self.scale_manager or UiScaleManager()
        unit = scale.px(config["button_width"]) + scale.px(config["spacing"])
        return max(1, available // unit or 1)

    def _select_icon_size(self, size):
        """滑动图标尺寸刻度时立即保存并刷新按钮预览。"""
        self._icon_size = self.manager.get_icon_size() if size is None else int(size)
        self.manager.set_icon_size(self._icon_size)
        self.icon_size_selector.set_current_size(self._icon_size)
        self._refresh_grid()


    def resizeEvent(self, event):
        """页面宽度变化后重新计算自适应列数。"""
        super().resizeEvent(event)
        if hasattr(self, "grid_layout"):
            self._refresh_grid()
