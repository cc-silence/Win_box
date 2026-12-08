"""主界面常用脚本的内嵌图标尺寸控制器。

主要作用：在堆栈页左下角提供一个无边框图标按钮和可展开的五档刻度滑条。
输入参数：允许的尺寸刻度和当前尺寸；不直接读取或写入配置文件。
返回值：通过 selected 信号传出用户当前选中的像素尺寸。
副作用：点击按钮改变滑条的显示状态，拖动滑条触发尺寸预览；保存由主页面负责。
调用限制：控件必须放在有足够横向空间的页面布局中。
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from modules.common_widgets.discrete_tick_slider import DiscreteTickSlider
from modules.common_widgets.icon_button import create_themed_icon_button
from modules.icon_utils import get_theme_icon
from modules.ui_scale_manager import UiScaleManager


class IconSizeSelector(QWidget):
    """无边框尺寸按钮和内嵌刻度滑条。"""

    selected = Signal(int)

    def __init__(self, steps, current_size, parent=None):
        super().__init__(parent)
        self.steps = tuple(int(step) for step in steps)
        self.current_size = min(self.steps, key=lambda step: abs(step - int(current_size)))
        self._light_theme = False
        self.setObjectName("quickSettingsIconSizeControl")

        self.toggle_button = create_themed_icon_button(
            self,
            ":/icons/images/icons/cil-equalizer.png",
            "显示或隐藏图标尺寸滑条",
        )
        self.toggle_button.setCheckable(True)
        self.toggle_button.setAutoExclusive(False)
        UiScaleManager.for_widget(self).bind_metrics(self.toggle_button, fixed_size=(32, 30))

        self.slider = DiscreteTickSlider(Qt.Horizontal, self)
        self.slider.setObjectName("quickSettingsIconSizeSlider")
        self.slider.setRange(min(self.steps), max(self.steps))
        self.slider.setSingleStep(1)
        self.slider.set_tick_configuration(self.steps)
        self.slider.setValue(self.current_size)
        UiScaleManager.for_widget(self).bind_metrics(self.slider, fixed_width=250)
        self.slider.setToolTip("拖动刻度调整常用脚本按钮和图标大小")
        self.slider.hide()

        layout = QHBoxLayout(self)
        UiScaleManager.for_widget(self).bind_layout(layout, margins=(0, 0, 0, 0), spacing=8)
        layout.addWidget(self.toggle_button, 0, Qt.AlignLeft | Qt.AlignBottom)
        layout.addWidget(self.slider, 0, Qt.AlignLeft | Qt.AlignBottom)

        self.toggle_button.clicked.connect(self._toggle_slider)
        self.slider.valueChanged.connect(self._on_slider_value_changed)
        self._refresh_icon()

    def set_light_theme(self, enabled):
        """切换尺寸按钮图标颜色。"""
        self._light_theme = bool(enabled)
        UiScaleManager.for_widget(self).apply_bound_metrics(self)
        self._refresh_icon()

    def set_current_size(self, size):
        """更新当前尺寸，不触发配置保存。"""
        self.current_size = min(self.steps, key=lambda step: abs(step - int(size)))
        self.slider.blockSignals(True)
        self.slider.setValue(self.current_size)
        self.slider.blockSignals(False)

    def _refresh_icon(self):
        self.toggle_button.setIcon(get_theme_icon(
            ":/icons/images/icons/cil-equalizer.png",
            self._light_theme,
        ))

    def _toggle_slider(self, checked):
        """用按钮选中状态控制滑条显示，不创建额外窗口。"""
        self.slider.setVisible(bool(checked))

    def _on_slider_value_changed(self, value):
        """把滑条值吸附到五个刻度并通知页面实时刷新。"""
        normalized = min(self.steps, key=lambda step: abs(step - value))
        if value != normalized:
            self.slider.blockSignals(True)
            self.slider.setValue(normalized)
            self.slider.blockSignals(False)
        if self.current_size == normalized:
            return
        self.current_size = normalized
        self.selected.emit(normalized)
