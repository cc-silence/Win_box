"""设置窗口外观预览控制器。

主要作用：集中处理设置窗口里的主题预览、全局缩放预览、字体预览、
软件配置树缩放预览；全局字体大小随整体界面缩放。

使用方式：SettingsWindow 创建 SettingsAppearanceController(window) 实例，
原窗口的私有方法 _preview_* / _apply_* / _commit_* 和 _current_font_*
现在都委托到此模块。此模块只做即时预览，不保存 settings.ini。
"""

from modules.app_settings import is_light_theme
from modules.ui_scale_manager import UiScaleManager
from modules.common_widgets.discrete_tick_slider import DiscreteTickSlider
from modules.settings_pages.settings_widgets import refresh_settings_tool_button_icons


class SettingsAppearanceController:
    """设置窗口外观预览控制器。

    输入参数：window 是 SettingsWindow 实例。
    副作用：会修改窗口样式、应用运行时字体/缩放，并发出主窗口预览信号。
    """

    def __init__(self, window):
        self._w = window

    def preview_theme(self, theme_name):
        """预览主题，不写配置文件。"""
        self.apply_theme_preview(theme_name)
        theme_path = self._w.config_manager.theme_path(theme_name)
        self._w.themeChanged.emit(str(theme_path) if theme_path else "")

    def apply_theme_preview(self, theme_name):
        """刷新设置窗口自身主题样式。"""
        light = is_light_theme(theme_name)
        # 供延迟构建的设置页按钮在首次创建时读取，避免只靠后续刷新修正图标颜色。
        self._w.setProperty("settingsLightTheme", light)
        frame = getattr(self._w, "window_frame", None)
        if frame is not None:
            frame.setProperty("settingsLightTheme", light)
        stylesheet = self._w._base_stylesheet(light, theme_name)
        self._w._active_settings_stylesheet = stylesheet
        # 嵌入设置页由 SettingsPageHost 给实际可见的 frame 应用 QSS。隐藏外壳不再
        # 重复 setStyleSheet，避免每次主题预览或首次打开触发两次整页 polish。
        if not getattr(self._w, "_embedded_page", False):
            self._w.setStyleSheet(stylesheet)
        self._w._apply_opaque_background(stylesheet, light)
        self._refresh_tool_icons(light)
        self._w.nav_panel.set_light_theme(light)
        for slider in self._w.findChildren(DiscreteTickSlider):
            slider.set_light_theme(light)
        if hasattr(self._w, "software_tree_scale_slider"):
            self.apply_software_tree_scale(self._w.software_tree_scale_slider.value())

    def _refresh_tool_icons(self, light_theme):
        """委托公共图标策略，刷新所有设置页小图标按钮。"""
        refresh_settings_tool_button_icons(self._w, light_theme)

    def _font_family(self):
        """返回当前选择的字体族配置值。"""
        return self._w.ui_font_combo.currentData() or "default"

    def _font_size(self):
        """返回当前选择的字体大小。"""
        return UiScaleManager.BASE_FONT_PT

    def current_font_family(self):
        """供 SettingsWindow 保存配置时使用。"""
        return self._font_family()

    def current_font_size(self):
        """供 SettingsWindow 保存配置时使用。"""
        return self._font_size()

    def current_scale(self):
        """返回四档控件对应的规范缩放值，不读取磁盘配置。"""
        return UiScaleManager.clamp_global_scale(self._w.ui_scale_combo.currentData())

    def preview_ui_scale(self, _index=None):
        """选档后立即预览，离散选项不再需要滑块合并计时器。"""
        self._apply_appearance()

    def preview_font(self, _index=None):
        """字体族与整体缩放共用一次外观刷新。"""
        self._apply_appearance()

    def _apply_appearance(self):
        """将控件值应用到当前设置页，并通知主窗口；不保存配置。"""
        scale, family = self.current_scale(), self._font_family()
        self._w.scale_manager = UiScaleManager(scale, family)
        self.apply_theme_preview(self._w.theme_combo.currentText())
        self._w.uiAppearanceChanged.emit(scale, family, UiScaleManager.BASE_FONT_PT)

    def flush_pending_appearance(self):
        """兼容设置提交入口；四档选择已经同步预览，无待处理任务。"""

    def discard_pending_appearance(self):
        """兼容设置取消入口；快照恢复仍由设置窗口负责。"""

    def preview_software_tree_scale(self, value):
        """预览软件配置树缩放。"""
        scale = self._w.software_items_manager.clamp_ui_scale(value)
        if self._w.software_tree_scale_value_label.value() != scale:
            self._w.software_tree_scale_value_label.setValue(scale)
        self.apply_software_tree_scale(scale)
        self._w.software_items_dirty = True

    def apply_software_tree_scale(self, scale):
        """应用软件配置树缩放。"""
        if not hasattr(self._w, "software_tree"):
            return
        self._w.scale_manager.apply_tree_widget(self._w.software_tree, scale)
