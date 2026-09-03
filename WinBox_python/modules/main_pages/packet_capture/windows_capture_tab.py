"""Windows 本机 Wi-Fi 握手抓取标签页。"""

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from modules.capture_services.models import WindowsCaptureCapabilities
from modules.main_pages.page_action_buttons import create_page_text_button
from .ui_helpers import create_capture_card, create_status_row, set_status_label


NPCAP_DOWNLOAD_URL = "https://npcap.com/#download"
WIRESHARK_DOWNLOAD_URL = "https://www.wireshark.org/download.html"


class WindowsCaptureTab(QWidget):
    """展示 Windows 抓握手前置条件，并提供无副作用的能力检测入口。

    参数：capture_service 是常驻抓包服务；parent 是父页面。
    副作用：点击检测会启动后台系统探测；安装入口只打开官方网站，不静默安装驱动。
    当前架构阶段开始抓包按钮保持禁用，避免在后端未完成前出现“界面有功能但不生效”。
    """

    def __init__(self, capture_service, parent=None):
        super().__init__(parent)
        self.capture_service = capture_service
        self.setObjectName("windowsCaptureTab")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        status_card, status_layout = create_capture_card(
            self,
            "本机抓包环境",
            "WinBox 只在 Npcap、Wireshark 命令行工具和无线网卡监控模式全部可用时启用本机握手抓取。",
        )
        npcap_row, self.npcap_status = create_status_row(status_card, "Npcap 驱动")
        tools_row, self.tools_status = create_status_row(status_card, "抓包与分析工具")
        adapter_row, self.adapter_status = create_status_row(status_card, "无线网卡监控模式")
        status_layout.addLayout(npcap_row)
        status_layout.addLayout(tools_row)
        status_layout.addLayout(adapter_row)

        self.reason_label = QLabel("点击“检测环境”读取当前电脑能力。", status_card)
        self.reason_label.setObjectName("captureNotice")
        self.reason_label.setWordWrap(True)
        status_layout.addWidget(self.reason_label)

        actions = QVBoxLayout()
        actions.setSpacing(6)
        self.probe_button = create_page_text_button(self, "检测环境", "后台检测 Npcap、dumpcap、tshark 和无线网卡监控模式。")
        self.npcap_button = create_page_text_button(self, "打开 Npcap 官网", "打开 Npcap 官方下载页面；安装时需勾选原始 802.11 支持。")
        self.wireshark_button = create_page_text_button(self, "打开 Wireshark 官网", "打开 Wireshark 官方下载页面。")
        self.start_button = create_page_text_button(self, "开始抓取握手", "环境和实际抓包后端完成后才可使用。")
        self.start_button.setEnabled(False)
        actions.addWidget(self.probe_button)
        actions.addWidget(self.npcap_button)
        actions.addWidget(self.wireshark_button)
        actions.addWidget(self.start_button)
        status_layout.addLayout(actions)
        root.addWidget(status_card)

        scope_card, scope_layout = create_capture_card(
            self,
            "能力边界",
            "本机模式依赖 Windows 无线网卡和驱动支持网络监控模式。普通联网能力不等于可以捕获原始 802.11 握手；不支持时请使用 OpenWrt 远程抓包。",
        )
        scope_label = QLabel("当前阶段：环境检测已接入；PCAPNG 会话、信道控制和握手验证后端待设备条件满足后接入。", scope_card)
        scope_label.setObjectName("captureDescription")
        scope_label.setWordWrap(True)
        scope_layout.addWidget(scope_label)
        root.addWidget(scope_card)
        root.addStretch(1)

        self.probe_button.clicked.connect(self.capture_service.probe_windows_capabilities_async)
        self.npcap_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(NPCAP_DOWNLOAD_URL)))
        self.wireshark_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(WIRESHARK_DOWNLOAD_URL)))
        self.capture_service.capabilitiesChanged.connect(self.apply_capabilities)
        self.capture_service.stateChanged.connect(self._on_state_changed)
        self.apply_capabilities(self.capture_service.windows_capabilities)

    def _on_state_changed(self, state):
        """检测期间禁用重复点击；其他抓包状态也由服务统一控制。"""

        checking = state == "checking"
        self.probe_button.setEnabled(not checking)
        self.probe_button.setText("正在检测..." if checking else "检测环境")

    def apply_capabilities(self, result):
        """把后台能力快照映射为三个状态行，不读取系统或配置。"""

        if not isinstance(result, WindowsCaptureCapabilities):
            return
        set_status_label(self.npcap_status, "已安装" if result.npcap_installed else "未安装", "ready" if result.npcap_installed else "blocked")
        tools_ready = bool(result.dumpcap_path and result.tshark_path)
        tool_text = "dumpcap 与 tshark 可用" if tools_ready else "缺少 dumpcap 或 tshark"
        set_status_label(self.tools_status, tool_text, "ready" if tools_ready else "blocked")
        supported = [item for item in result.adapters if item.monitor_mode_supported is True]
        rejected = [item for item in result.adapters if item.monitor_mode_supported is False]
        if supported:
            adapter_text = "支持：" + "、".join(item.description for item in supported)
            adapter_state = "ready"
        elif rejected:
            adapter_text = "不支持：" + "、".join(item.description for item in rejected)
            adapter_state = "blocked"
        else:
            adapter_text = "未能确认"
            adapter_state = "unknown"
        set_status_label(self.adapter_status, adapter_text, adapter_state)
        self.reason_label.setText("\n".join(result.reasons) if result.reasons else "环境检测通过。")
        # 架构阶段不把“检测通过”伪装成已实现抓包；实际后端接入后再统一开放。
        self.start_button.setEnabled(False)
