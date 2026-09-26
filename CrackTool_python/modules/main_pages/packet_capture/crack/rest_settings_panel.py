"""定时休息设置卡，复用公共数字框与现有抓包页面样式。"""
from PySide6.QtCore import Signal, QSignalBlocker
from PySide6.QtWidgets import QGroupBox, QCheckBox, QVBoxLayout
from modules.common_widgets.spin_box import CommonSpinBox
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.main_pages.packet_capture.ui_helpers import create_form_row


class RestSettingsPanel(QGroupBox):
    """只收集偏好；修改实时应用到当前队列。"""
    settingsChanged = Signal()

    def __init__(self, parent=None):
        super().__init__("定时休息", parent)
        self.setObjectName("captureToolGroup")
        self.setToolTip("按已用时间累计，包含准备、调优及信号和字典切换，不计暂停和休息；休息不是温度保护。修改立即生效；中途开启从开启时开始累计。")
        card = self
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 12, 6, 8)
        layout.setSpacing(7)
        self.enabled = QCheckBox("启用定时休息", card)
        self.enabled.setObjectName("captureCheckBox")
        self.enabled.setToolTip("到达间隔后请求暂停，确认暂停才开始休息；休息结束自动继续。手动暂停后不会自动唤醒。")
        layout.addWidget(self.enabled)
        self.interval = CommonSpinBox(card)
        self.duration = CommonSpinBox(card)
        for control in (self.interval, self.duration):
            control.setObjectName("captureSpinBox")
            control.setRange(1, 1440)
            control.setSuffix(" 分钟")
            control.valueChanged.connect(lambda _value: self.settingsChanged.emit())
        layout.addLayout(create_form_row(card, "运行间隔", self.interval,
            "累计运行多少分钟后休息；包含准备和调优，不计手动暂停及休息。准备中到点会等待引擎可暂停。默认 30 分钟。", label_width=56))
        layout.addLayout(create_form_row(card, "休息时间", self.duration,
            "引擎确认暂停后休息多少分钟。默认 5 分钟；可在跑包页面提前继续或保持暂停。", label_width=56))
        self.enabled.toggled.connect(self._enabled_changed)
        self.load_settings({})

    def _enabled_changed(self, checked):
        self.interval.setEnabled(checked)
        self.duration.setEnabled(checked)
        self.settingsChanged.emit()

    def load_settings(self, data):
        values = CaptureSettingsManager.normalize_rest_settings(data)
        blockers = [QSignalBlocker(control) for control in (self.enabled, self.interval, self.duration)]
        self.enabled.setChecked(values["rest_enabled"])
        self.interval.setValue(values["rest_interval_minutes"])
        self.duration.setValue(values["rest_duration_minutes"])
        self.interval.setEnabled(values["rest_enabled"])
        self.duration.setEnabled(values["rest_enabled"])
        del blockers

    def collect_settings(self):
        return {"rest_enabled": self.enabled.isChecked(),
                "rest_interval_minutes": self.interval.value(),
                "rest_duration_minutes": self.duration.value()}
