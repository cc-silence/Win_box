"""OpenWrt 常规抓包页右侧操作栏。"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QGroupBox, QLabel, QSpinBox, QVBoxLayout, QWidget

from modules.main_pages.page_action_buttons import create_page_text_button


class CaptureToolPanel(QWidget):
    """集中展示扫描、握手、PMKID、WPS 和猜密码入口。

    当前架构阶段只发出动作信号。OpenWrtPage 根据连接、依赖和任务快照控制按钮状态，
    不在本组件执行命令或创建 worker。
    """

    settingsChanged = Signal()
    actionRequested = Signal(str)
    advancedWpsRequested = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setObjectName("captureToolPanel")
        # 操作按钮在任务状态切换时可能被禁用。容器本身可接收焦点但不可编辑，
        # 用它承接焦点可避免 Qt 自动跳到下一个数字输入框。
        self.setFocusPolicy(Qt.StrongFocus)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        # 四个操作阶段之间使用明显大于组内的留白，让用户能按从上到下的流程阅读。
        root.setSpacing(10)

        condition_group, condition_layout = self._group("工作条件")
        mode_label = self._field_label("模式", condition_group)
        self.mode_combo = QComboBox(condition_group)
        self.mode_combo.setObjectName("captureComboBox")
        self.mode_combo.addItem("全局自动", "global")
        self.mode_combo.addItem("手动过滤", "filter")
        condition_layout.addWidget(mode_label)
        condition_layout.addWidget(self.mode_combo)
        band_label = self._field_label("频段", condition_group)
        self.band_combo = QComboBox(condition_group)
        self.band_combo.setObjectName("captureComboBox")
        self.band_combo.addItems(["2.4G", "5G"])
        condition_layout.addWidget(band_label)
        condition_layout.addWidget(self.band_combo)
        root.addWidget(condition_group)

        scan_group, scan_layout = self._group("信号扫描")
        self.scan_seconds = self._spin(scan_group, 5, 120, " 秒")
        scan_layout.addWidget(self._field_label("扫描时间", scan_group))
        scan_layout.addWidget(self.scan_seconds)
        self.scan_button = self._button(scan_group, "开始扫描", "scan")
        scan_layout.addWidget(self.scan_button)
        root.addWidget(scan_group)

        handshake_group, handshake_layout = self._group("握手抓取")
        self.capture_seconds = self._spin(handshake_group, 0, 3600, " 秒")
        handshake_layout.addWidget(self._field_label("单目标超时", handshake_group))
        handshake_layout.addWidget(self.capture_seconds)
        self.handshake_button = self._button(handshake_group, "开始常规抓包", "handshake")
        handshake_layout.addWidget(self.handshake_button)
        self.pmkid_button = self._button(handshake_group, "开始 PMKID 抓包", "pmkid")
        handshake_layout.addWidget(self.pmkid_button)
        root.addWidget(handshake_group)

        other_group, other_layout = self._group("其他方式")
        other_layout.addWidget(self._subsection_label("WPS / Pin", other_group))
        self.wps_button = self._button(other_group, "开始秒 Pin", "wps")
        self.advanced_wps_button = create_page_text_button(other_group, "高级 Pin", "打开普通 Pin、秒 Pin和离线 Pin 参数窗口。")
        self.advanced_wps_button.setFixedHeight(26)
        self.advanced_wps_button.clicked.connect(self.advancedWpsRequested)
        other_layout.addWidget(self.wps_button)
        other_layout.addWidget(self.advanced_wps_button)
        risk_label = self._subsection_label("在线密码验证 · 高风险", other_group)
        risk_label.setProperty("risk", True)
        other_layout.addWidget(risk_label)
        self.password_button = self._button(other_group, "开始猜密码", "password")
        self.password_button.setProperty("riskAction", True)
        other_layout.addWidget(self.password_button)
        root.addWidget(other_group)
        root.addStretch(1)

        self.load_settings(settings)
        self.mode_combo.currentIndexChanged.connect(lambda _index: self.settingsChanged.emit())
        self.band_combo.currentTextChanged.connect(lambda _text: self.settingsChanged.emit())
        self.scan_seconds.lineEdit().editingFinished.connect(self.settingsChanged)
        self.capture_seconds.lineEdit().editingFinished.connect(self.settingsChanged)

    @staticmethod
    def _spin(parent, minimum, maximum, suffix):
        spin = QSpinBox(parent)
        spin.setObjectName("captureSpinBox")
        spin.setRange(minimum, maximum)
        spin.setSuffix(suffix)
        return spin

    def _button(self, parent, text, action):
        button = create_page_text_button(self, text, text)
        # 公共按钮 QSS 的 min-height 还会叠加边框和内边距；这里固定外部实际高度，
        # 只压缩窄命令栏，不影响下载、更新等其他主页面按钮。
        button.setFixedHeight(26)
        button.setProperty("captureAction", action)
        button.clicked.connect(
            lambda _checked=False, control=button: self.actionRequested.emit(
                str(control.property("captureAction"))
            )
        )
        return button

    def _group(self, title):
        """创建标题居中嵌入边框的紧凑操作分组。"""

        group = QGroupBox(title, self)
        group.setObjectName("captureToolGroup")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(6, 12, 6, 6)
        layout.setSpacing(5)
        return group, layout

    @staticmethod
    def _field_label(text, parent):
        """创建弱化的字段标签，让分组标题和操作按钮保持更高视觉权重。"""

        label = QLabel(text, parent)
        label.setObjectName("captureToolFieldLabel")
        return label

    @staticmethod
    def _subsection_label(text, parent):
        """创建同一阶段内的轻量子标题，不增加新的边框。"""

        label = QLabel(text, parent)
        label.setObjectName("captureToolSubsectionLabel")
        return label

    def load_settings(self, settings):
        """从 OpenWrt 配置回显工具栏公共参数。"""

        mode = str(settings.get("mode", "filter"))
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(mode)))
        self.band_combo.setCurrentText(str(settings.get("band", "2.4G")))
        self.scan_seconds.setValue(int(settings.get("scan_seconds", 24)))
        self.capture_seconds.setValue(int(settings.get("idle_timeout_seconds", 180)))
        self._apply_mode_visibility()
        self.mode_combo.currentIndexChanged.connect(self._apply_mode_visibility)

    def collect_settings(self):
        """返回工具栏控制的配置字段。"""

        return {
            "mode": self.mode_combo.currentData(),
            "band": self.band_combo.currentText(),
            "scan_seconds": self.scan_seconds.value(),
            "idle_timeout_seconds": self.capture_seconds.value(),
        }

    def _apply_mode_visibility(self):
        global_mode = self.mode_combo.currentData() == "global"
        self.band_combo.setEnabled(not global_mode)
        if global_mode:
            self.band_combo.setCurrentText("2.4G")

    def set_action_availability(self, connected, busy, enabled_features, task_type=""):
        """按连接、任务和功能开关统一控制动作，不自行判断依赖细节。"""

        enabled = bool(connected and not busy)
        mapping = {
            self.scan_button: "scan",
            self.handshake_button: "handshake",
            self.pmkid_button: "pmkid",
            self.wps_button: "wps",
            self.advanced_wps_button: "wps",
            self.password_button: "password",
        }
        # 扫描进行中保留同一入口作为停止按钮，避免用户只能等待超时或关闭程序。
        # 其他高风险抓包入口仍保持禁用，确保无线环境始终只有一个任务所有者。
        scan_running = busy and task_type == "wifi_scan"
        pmkid_running = busy and task_type in {"pmkid_global", "pmkid_filter"}
        handshake_running = busy and task_type == "handshake"
        for button, feature in mapping.items():
            if button in {self.scan_button, self.pmkid_button, self.handshake_button}:
                continue
            self._set_button_enabled(button, enabled and bool(enabled_features.get(feature, False)))
        if scan_running:
            self.scan_button.setText("停止扫描")
            self.scan_button.setProperty("captureAction", "stop")
            self._set_button_enabled(self.scan_button, bool(connected))
        else:
            self.scan_button.setText("开始扫描")
            self.scan_button.setProperty("captureAction", "scan")
            # 未连接时仍允许点击并显示明确的“先登录”提示；连接后检查 scan 依赖。
            self._set_button_enabled(
                self.scan_button,
                not connected or (not busy and bool(enabled_features.get("scan", False))),
            )
        if pmkid_running:
            self.pmkid_button.setText("停止 PMKID")
            self.pmkid_button.setProperty("captureAction", "stop")
            self._set_button_enabled(self.pmkid_button, bool(connected))
        else:
            self.pmkid_button.setText("开始 PMKID 抓包")
            self.pmkid_button.setProperty("captureAction", "pmkid")
            # 与扫描入口一致：未登录时允许点击并解释前置条件；登录后再检查依赖。
            self._set_button_enabled(
                self.pmkid_button,
                not connected or (not busy and bool(enabled_features.get("pmkid", False))),
            )
        if handshake_running:
            self.handshake_button.setText("停止定向任务")
            self.handshake_button.setProperty("captureAction", "stop")
            self._set_button_enabled(self.handshake_button, bool(connected))
        else:
            self.handshake_button.setText("开始常规抓包")
            self.handshake_button.setProperty("captureAction", "handshake")
            self._set_button_enabled(
                self.handshake_button,
                not connected or (not busy and bool(enabled_features.get("handshake", False))),
            )
        # 运行中的按钮使用 hover 样式 + 循环扫光（蓝色边框），与未开始明确区分。
        # 复用 SweepButton 引导模式的视觉；状态未变化时不重复调用，避免每次快照
        # 刷新都重启扫光动画导致扫光冻结在起始位置。
        self._sync_running_visual(self.scan_button, scan_running)
        self._sync_running_visual(self.pmkid_button, pmkid_running)
        self._sync_running_visual(self.handshake_button, handshake_running)

    def _set_button_enabled(self, button, enabled):
        """安全更新动作按钮状态，防止 Qt 自动将焦点跳到表单输入框。"""

        enabled = bool(enabled)
        if button.isEnabled() and not enabled and button.hasFocus():
            self.setFocus(Qt.OtherFocusReason)
        button.setEnabled(enabled)

    @staticmethod
    def _sync_running_visual(button, running):
        """同步运行中按钮的视觉状态，未变化时跳过。"""

        running = bool(running)
        if bool(button.property("guided")) != running:
            button.set_guided_mode(running)
