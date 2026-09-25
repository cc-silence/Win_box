"""独立软件的外观设置；与任务参数分开保存，不影响已冻结的任务。"""
from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from modules.common_widgets.combo_box import CommonComboBox
from modules.config_manager import ConfigManager
from modules.main_pages.packet_capture.ui_helpers import create_capture_card, create_form_row
from modules.ui_scale_manager import UiScaleManager


class AppearancePanel(QWidget):
    """复用原有表单与选项，将统一缩放、字体和关闭行为交给窗口处理。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        card, layout = create_capture_card(self, "界面外观", "缩放同时调整文字与控件；信息窗口可临时调整文字，重启恢复默认。")
        root.addWidget(card)
        self.scale_combo = CommonComboBox(card)
        for level, label in zip(UiScaleManager.GLOBAL_LEVELS, ("标准", "较大", "大", "特大")):
            self.scale_combo.addItem(f"{label}（{level}%）", level)
        self.font_combo = CommonComboBox(card)
        for label, value in (("默认字体（微软雅黑）", "default"), ("微软雅黑（粗体）", "bold"),
                             ("宋体", "SimSun"), ("黑体", "SimHei"), ("微软雅黑", "Microsoft YaHei"),
                             ("楷体", "KaiTi"), ("仿宋", "FangSong"), ("Arial", "Arial"), ("Consolas", "Consolas")):
            self.font_combo.addItem(label, value)
        self.close_combo = CommonComboBox(card)
        for label, value in (("每次询问", "ask"), ("留在托盘", "tray"), ("退出软件", "exit")):
            self.close_combo.addItem(label, value)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        layout.addLayout(row)
        for label, control, stretch in (("界面缩放", self.scale_combo, 1),
                                        ("界面字体", self.font_combo, 2),
                                        ("关闭按钮", self.close_combo, 1)):
            column = QVBoxLayout()
            column.setSpacing(6)
            title = QLabel(label, card)
            title.setObjectName("captureFormLabel")
            control.setObjectName("captureComboBox")
            control.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            control.setSizeAdjustPolicy(CommonComboBox.AdjustToMinimumContentsLengthWithIcon)
            control.setMinimumContentsLength(6 if stretch == 1 else 10)
            column.addWidget(title)
            column.addWidget(control)
            row.addLayout(column, stretch)
        self.refresh()
        self.scale_combo.currentIndexChanged.connect(self._changed)
        self.font_combo.currentIndexChanged.connect(self._changed)
        self.close_combo.currentIndexChanged.connect(self._changed)

    def refresh(self):
        """从已保存的外观恢复选项；失败回滚也走同一入口。"""
        config = ConfigManager().load()
        values = ((self.scale_combo, int(config.get("ui", "scale"))),
                  (self.font_combo, config.get("ui", "font")),
                  (self.close_combo, config.get("runtime", "close_button_action")))
        for combo, value in values:
            with QSignalBlocker(combo):
                combo.setCurrentIndex(max(0, combo.findData(value)))

    def _changed(self):
        window = self.window()
        if not window.set_appearance(self.scale_combo.currentData(), self.font_combo.currentData(),
                                     self.close_combo.currentData()):
            self.refresh()
