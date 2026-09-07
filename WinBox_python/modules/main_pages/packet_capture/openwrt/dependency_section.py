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
        self._busy = False
        # 各功能总开关：关掉后常规页对应入口停用（下次检查依赖后生效）。
        # 悬停提示只讲人话：这个开关管哪个按钮、关掉有啥影响。
        features = (
            ("scan", "信号扫描", "管“开始扫描”按钮。关掉后不能扫周围 Wi-Fi；扫描只读信号，不改路由器配置。"),
            ("pmkid", "PMKID", "管“开始 PMKID 抓包”按钮。关掉后不能做 PMKID 采集；PMKID 是被动收包，不发断连。"),
            ("handshake", "常规抓包", "管“开始常规抓包”按钮。关掉后不能定向抓握手；只抓你勾选的目标。"),
            ("wps", "秒 Pin", "管秒 Pin 和高级 Pin 入口。跑在路由器上，耗时长，部分路由器会锁 WPS，导致后续连不上。"),
            ("password", "猜密码", "管“开始猜密码”入口。高风险：会改路由器无线和网络配置（动前先备份），只能测自己的网络。"),
        )
        enabled = settings.get("enabled_features", {})
        for key, title, tip in features:
            checkbox = QCheckBox(title, self.card)
            checkbox.setObjectName("captureCheckBox")
            checkbox.setToolTip(tip)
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
        self.install_button.setToolTip(
            "检查路由器上缺哪些抓包软件，安装前会列出清单让你确认。\n"
            "装的是路由器端软件，不动 Windows；连不上路由器时点不了。"
        )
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
        self.install_button.setEnabled(connected and not self._busy)

    def set_busy(self, busy):
        """任务执行中禁用安装按钮；结束后恢复。"""

        self._busy = bool(busy)
        self.install_button.setEnabled(
            all(control.isEnabled() for control in self.checks.values())
            and not self._busy)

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
