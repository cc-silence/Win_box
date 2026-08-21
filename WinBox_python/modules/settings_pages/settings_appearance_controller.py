"""设置窗口外观预览控制器。

主要作用：集中处理设置窗口里的主题预览、全局缩放预览、字体预览、
字体大小预览和软件配置树缩放预览。

使用方式：SettingsWindow 创建 SettingsAppearanceController(window) 实例，
原窗口的私有方法 _preview_* / _apply_* / _commit_* 和 _current_font_*
现在都委托到此模块。此模块只做即时预览，不保存 settings.ini。
"""

from PySide6.QtCore import QTimer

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
        # 滑块会连续发出大量 valueChanged。只合并连续输入的昂贵样式重建，
        # 数值框仍在每个刻度立即更新，用户停止拖动后再应用最终外观。
        self._appearance_timer = QTimer(window)
        self._appearance_timer.setSingleShot(True)
        self._appearance_timer.setInterval(80)
        self._appearance_timer.timeout.connect(self._apply_pending_appearance)
        self._pending_appearance = None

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
        return UiScaleManager.clamp_font_size(self._w.ui_font_size_value_label.value())

    def current_font_family(self):
        """供 SettingsWindow 保存配置时使用。"""
        return self._font_family()

    def current_font_size(self):
        """供 SettingsWindow 保存配置时使用。"""
        return self._font_size()

    def preview_ui_scale(self, value):
        """预览全局缩放。"""
        scale = UiScaleManager.clamp_global_scale(value)
        if self._w.ui_scale_value_label.value() != scale:
            self._w.ui_scale_value_label.setValue(scale)
        self._queue_appearance_preview(scale, self._font_family(), self._font_size())

    def preview_font(self):
        """预览字体族。"""
        family = self._font_family()
        scale = UiScaleManager.clamp_global_scale(self._w.ui_scale_value_label.value())
        font_size = self._font_size()
        self._queue_appearance_preview(scale, family, font_size)

    def preview_font_size(self, value):
        """预览字体大小。"""
        font_size = UiScaleManager.clamp_font_size(value)
        if self._w.ui_font_size_value_label.value() != font_size:
            self._w.ui_font_size_value_label.setValue(font_size)
        family = self._font_family()
        scale = UiScaleManager.clamp_global_scale(self._w.ui_scale_value_label.value())
        self._queue_appearance_preview(scale, family, font_size)

    def _queue_appearance_preview(self, scale, family, font_size):
        """合并连续外观输入，延迟执行一次完整预览。

        参数：scale、family、font_size 是当前控件中未保存的外观值。
        返回值：无。
        副作用：覆盖尚未执行的预览参数，并重启 80ms 单次计时器。
        """
        self._pending_appearance = (scale, family, font_size)
        self._appearance_timer.start()

    def _apply_pending_appearance(self):
        """执行已合并的最终外观预览。

        参数：无。返回值：无。
        副作用：重建设置页面样式，并通知主窗口应用一次完整外观状态。
        """
        appearance = self._pending_appearance
        self._pending_appearance = None
        if appearance is None:
            return
        scale, family, font_size = appearance
        self._w.scale_manager = UiScaleManager(scale, family, font_size)
        self.apply_theme_preview(self._w.theme_combo.currentText())
        # 只发送完整外观信号。主题未变化时不能发送 themeChanged，避免宿主重复设置整份 QSS。
        self._w.uiAppearanceChanged.emit(scale, family, font_size)

    def flush_pending_appearance(self):
        """在用户确定前立即应用待处理预览。

        参数：无。返回值：无。
        副作用：停止合并计时器，并同步应用最后一次滑块/字体输入。
        """
        if self._pending_appearance is None and not self._appearance_timer.isActive():
            return
        if self._appearance_timer.isActive():
            self._appearance_timer.stop()
        self._apply_pending_appearance()

    def discard_pending_appearance(self):
        """在用户取消设置时丢弃尚未执行的预览。

        参数：无。返回值：无。
        副作用：停止计时器并清除待处理外观值，不修改当前界面。
        """
        self._appearance_timer.stop()
        self._pending_appearance = None

    def commit_ui_scale_spinbox(self):
        """数字输入框按 Enter 后提交缩放预览。"""
        scale = UiScaleManager.clamp_global_scale(self._w.ui_scale_value_label.value())
        if self._w.ui_scale_slider.value() != scale:
            self._w.ui_scale_slider.setValue(scale)
        else:
            self.preview_ui_scale(scale)

    def commit_font_size_spinbox(self):
        """字体尺寸数字框按 Enter 后提交。"""
        font_size = UiScaleManager.clamp_font_size(self._w.ui_font_size_value_label.value())
        if self._w.ui_font_size_slider.value() != font_size:
            self._w.ui_font_size_slider.setValue(font_size)
        else:
            self.preview_font_size(font_size)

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
