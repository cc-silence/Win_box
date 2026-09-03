"""OpenWrt 抓包依赖展示分组。"""

from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton

from modules.main_pages.packet_capture.ui_helpers import create_capture_card


class DependencySection:
    """展示功能开关和依赖状态，安装按钮只发出页面动作。"""

    def __init__(self, parent, settings, action_callback):
        self.card, self.layout = create_capture_card(
            parent,
            "OpenWrt 路由器依赖",
            "这些软件安装在 OpenWrt 路由器上，不安装到 Windows。登录后检查 aircrack-ng、hcxdumptool、reaver 和 SFTP；安装前会显示 opkg 软件包清单并要求确认。",
        )
        self.checks = {}
        self.statuses = {}
        features = (
            ("scan", "信号扫描"),
            ("pmkid", "PMKID"),
            ("handshake", "常规抓包"),
            ("wps", "秒 Pin"),
            ("password", "猜密码"),
        )
        enabled = settings.get("enabled_features", {})
        for key, title in features:
            checkbox = QCheckBox(title, self.card)
            checkbox.setObjectName("captureCheckBox")
            checkbox.setChecked(bool(enabled.get(key, True)))
            status = QLabel("未检测", self.card)
            status.setObjectName("captureStatusValue")
            self.checks[key] = checkbox
            self.statuses[key] = status
            # 使用卡片布局的横向行，保持标签和状态在同一基线。
            from PySide6.QtWidgets import QHBoxLayout
            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(checkbox)
            line.addStretch(1)
            line.addWidget(status)
            self.layout.addLayout(line)
            checkbox.toggled.connect(lambda _checked, feature=key: action_callback(f"feature:{feature}"))
        self.install_button = QPushButton("检查并安装路由器依赖", self.card)
        self.install_button.setObjectName("captureSecondaryButton")
        self.install_button.setEnabled(False)
        self.install_button.clicked.connect(lambda: action_callback("install_dependencies"))
        self.layout.addWidget(self.install_button)

    def enabled_features(self):
        """返回功能开关快照。"""

        return {key: control.isChecked() for key, control in self.checks.items()}

    def set_connected(self, connected):
        """只有 SSH 连接建立后允许修改依赖开关或安装。"""

        for control in self.checks.values():
            control.setEnabled(connected)
        self.install_button.setEnabled(connected)

    def apply_snapshot(self, snapshot):
        """刷新依赖状态标签，不改变用户功能开关。"""

        for item in snapshot.dependencies:
            status = self.statuses.get(item.key)
            if status is None:
                continue
            text = {
                "ready": "已安装",
                "missing": "缺少依赖",
                "unsupported": "不支持",
                "checking": "检测中",
            }.get(item.state.value, "未检测")
            status.setText(text)
