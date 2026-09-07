"""OpenWrt 抓包设置页。"""

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget

from modules.main_pages.page_action_buttons import create_page_icon_button
from modules.main_pages.packet_capture.ui_helpers import create_capture_card, create_form_row, create_path_row
from .connection_section import ConnectionSection
from .dependency_section import DependencySection
from .device_status_panel import DeviceStatusPanel
from .resource_picker import OpenWrtResourcePicker


class CaptureSettingsPage(QWidget):
    """按职责展示 SSH、设备、依赖、抓包和猜密码设置。

    参数：service 是业务服务；settings 是标准化 OpenWrt 配置；action_callback 接收
    普通动作名。页面只收集设置，不执行 SSH、opkg、UCI 或无线命令。
    """

    settingsChanged = Signal()
    actionRequested = Signal(str)

    def __init__(self, service, settings, info_panel=None, parent=None):
        super().__init__(parent)
        self.service = service
        self.resource_picker = OpenWrtResourcePicker(self)
        self.setObjectName("openwrtCaptureSettingsPage")
        self.setFocusPolicy(Qt.StrongFocus)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        from modules.common_widgets.bounce_scroll_area import BounceScrollArea
        self.scroll_area = BounceScrollArea(self)
        self.scroll_area.setObjectName("captureScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(BounceScrollArea.NoFrame)
        content = QWidget(self.scroll_area)
        content.setObjectName("openwrtCaptureSettingsContent")
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        self.scroll_area.setWidget(content)
        outer.addWidget(self.scroll_area, 3)
        self.info_panel = info_panel
        if self.info_panel is not None:
            self.info_panel.setMinimumWidth(220)
            self.info_panel.setMaximumWidth(360)
            outer.addWidget(self.info_panel, 1)

        self.connection = ConnectionSection(
            content,
            settings,
            self._request,
            password_callback=self.service.set_openwrt_password,
            remember_callback=self._sync_saved_password,
            identity_callback=self._reload_saved_password_for_identity,
        )
        # 页面可能在托盘待机释放后重建；仅从常驻服务内存恢复本次进程的密码，
        # 不读取配置文件。登出、失败或拒绝指纹后快照会触发清空。
        self._load_saved_password()
        self.connection.private_key_button.clicked.connect(
            lambda: self.resource_picker.choose_private_key(self.connection.private_key)
        )
        self.connection.private_key.editingFinished.connect(self.settingsChanged)
        self.connection.auth_method.currentIndexChanged.connect(
            lambda _index: self.settingsChanged.emit()
        )
        root.addWidget(self.connection.card)
        device_card, device_layout = create_capture_card(content, "设备信息", "SSH 登录完成后显示 OpenWrt 版本、架构、无线 radio、内存、存储和 SFTP 状态。")
        self.device_status = DeviceStatusPanel(device_card)
        device_layout.addWidget(self.device_status)
        root.addWidget(device_card)
        self.dependencies = DependencySection(content, settings, self._request)
        root.addWidget(self.dependencies.card)
        self._build_capture_options(content, root, settings)
        self._build_password_options(content, root, settings)
        root.addStretch(1)

        service.openwrtSnapshotChanged.connect(self._apply_snapshot)
        self._apply_snapshot(service.openwrt_snapshot)

    def _build_capture_options(self, parent, root, settings):
        """创建抓包保存、轮询、超时和安全开关设置。"""

        card, layout = create_capture_card(parent, "抓包设置", "这些设置同时供扫描、PMKID和定向握手任务使用。原始 PCAPNG 默认保留。")
        self.output_dir = QLineEdit(card)
        self.output_dir.setObjectName("captureLineEdit")
        self.output_dir_button = create_page_icon_button(
            card,
            ":/icons/images/icons/cil-folder-open.png",
            "选择 Windows 本地抓包结果目录。",
        )
        self.refresh_seconds = QSpinBox(card)
        self.refresh_seconds.setObjectName("captureSpinBox")
        self.refresh_seconds.setRange(1, 60)
        self.refresh_seconds.setSuffix(" 秒")
        self.handshake_rounds = QSpinBox(card)
        self.handshake_rounds.setObjectName("captureSpinBox")
        self.handshake_rounds.setRange(1, 99)
        self.handshake_rounds.setSuffix(" 轮")
        self.handshake_rounds.setToolTip(
            "多目标定向抓包时，对每个未出可跑包结果的目标重复抓取的轮数，范围 1-99，默认 3 轮。\n"
            "勾选“无限循环”后忽略该数字，直到手动停止或全部目标出结果才结束。\n"
            "轮数越多耗时越长；建议保持默认。"
        )
        self.handshake_rounds_infinite = QCheckBox("无限循环（手动停止前一直抓）", card)
        self.handshake_rounds_infinite.setObjectName("captureCheckBox")
        self.handshake_rounds_infinite.setToolTip(
            "勾选后多目标定向抓包无限循环，直到手动停止或全部目标已出可跑包结果。\n"
            "与轮数设置互斥：勾选时轮数输入框禁用。\n"
            "注意：长时间抓包会持续占用无线网卡，仅在需要时开启。"
        )
        self.keep_raw = QCheckBox("保留原始 PCAPNG", card)
        self.keep_raw.setObjectName("captureCheckBox")
        self.keep_raw.setToolTip(
            "默认保留原始包。\n"
            "关闭后：定向抓包在 22000 成功生成时删除原始 CAP、只留 22000；22000 没生成"
            "（开关关闭或生成失败）时仍保留原始包，不会把唯一证据删掉；连无法解析的"
            "包也不保留（有丢证据风险，默认开启保留）。\n"
            "PMKID 的 22000 转换还没实现，暂时不受影响，原始包仍保留。"
        )
        self.generate_22000 = QCheckBox("生成 Hashcat 22000", card)
        self.generate_22000.setObjectName("captureCheckBox")
        self.generate_22000.setToolTip(
            "定向抓包抓到可跑包组合时，顺手生成 Hashcat 能直接跑的 22000 文件"
            "（M1+M2、M2+M3 或单 PMKID 组合）。\n"
            "隐藏 Wi-Fi 没有信号名、做不出 22000，会明说原因。\n"
            "PMKID 的转换还没实现。建议保持开启。"
        )
        self.auto_open = QCheckBox("任务完成后打开结果目录", card)
        self.auto_open.setObjectName("captureCheckBox")
        self.auto_open.setToolTip(
            "开启后，定向抓包和 PMKID 任务成功、且确实有文件落盘时，自动打开结果目录。\n"
            "不勾选也不丢文件，自己点“打开包存储目录”就行。"
        )
        self.active_deauth = QCheckBox("允许主动断连（默认开启）", card)
        self.active_deauth.setObjectName("captureCheckBox")
        self.active_deauth.setToolTip(
            "仅定向握手任务使用。开启后会对目标的已连接客户端逐个发送少量去认证帧，"
            "迫使其短暂断线重连；客户端会短暂断网（通常几秒自动恢复）。\n"
            "只能用于自有或已获明确授权的网络；每次开始任务前仍会再次要求确认。\n"
            "注意：部分 mt76 驱动注入会导致本机无线中断，该类设备请保持关闭。"
        )
        layout.addLayout(create_path_row(card, "保存目录", self.output_dir, self.output_dir_button, "选择基础目录后会自动使用其下的 winbox抓包 文件夹；界面显示绝对路径，配置保存为便携路径。"))
        layout.addLayout(create_form_row(card, "刷新间隔", self.refresh_seconds, "同步远端 CSV/PCAPNG 的间隔，范围 1-60 秒。"))
        layout.addLayout(create_form_row(card, "定向抓包轮数", self.handshake_rounds, "多目标定向抓包的重复轮数，范围 1-99，默认 3 轮；勾选无限循环后忽略该数字。"))
        layout.addWidget(self.handshake_rounds_infinite)
        layout.addWidget(self.keep_raw)
        layout.addWidget(self.generate_22000)
        layout.addWidget(self.auto_open)
        layout.addWidget(self.active_deauth)
        self.clear_history_button = QPushButton(card)
        self.clear_history_button.setObjectName("captureSecondaryButton")
        self.clear_history_button.setToolTip(
            "清除已抓出可用包的信号记忆（BSSID 名单），状态列恢复为待处理。\n"
            "只删记忆名单，不删除任何包文件；下次抓出可用包会重新记住。\n"
            "BSSID 变了（如换网卡）就认不出，需要重抓。"
        )
        self.clear_history_button.clicked.connect(
            lambda: self._request("clear_verified_history")
        )
        layout.addWidget(self.clear_history_button)
        root.addWidget(card)
        self.output_dir.setText(
            str(
                self.resource_picker.settings_manager.normalized_output_dir(
                    settings.get("output_dir", "")
                )
            )
        )
        self.refresh_seconds.setValue(int(settings.get("refresh_seconds", 10)))
        self.handshake_rounds.setValue(int(settings.get("handshake_rounds", 3)))
        self.handshake_rounds_infinite.setChecked(bool(settings.get("handshake_rounds_infinite", False)))
        # 两种设置互斥：勾选无限循环时轮数输入框禁用，避免用户误以为数字仍生效。
        self.handshake_rounds.setEnabled(not self.handshake_rounds_infinite.isChecked())
        self.keep_raw.setChecked(bool(settings.get("keep_raw_capture", True)))
        self.generate_22000.setChecked(bool(settings.get("generate_22000", True)))
        self.auto_open.setChecked(bool(settings.get("auto_open_dir", True)))
        self.active_deauth.setChecked(bool(settings.get("active_deauth", True)))
        self._refresh_history_button()
        self.output_dir.editingFinished.connect(self._normalize_output_dir)
        self.output_dir_button.clicked.connect(lambda: self.resource_picker.choose_output_dir(self.output_dir))
        self.refresh_seconds.lineEdit().editingFinished.connect(self.settingsChanged)
        self.handshake_rounds.lineEdit().editingFinished.connect(self.settingsChanged)
        self.handshake_rounds_infinite.toggled.connect(self._sync_rounds_enabled)
        for control in (self.keep_raw, self.generate_22000, self.auto_open, self.active_deauth):
            control.toggled.connect(lambda _checked: self.settingsChanged.emit())

    def _sync_rounds_enabled(self, infinite):
        """无限循环与轮数互斥：勾选时禁用轮数输入框，同时标记配置已改。"""

        self.handshake_rounds.setEnabled(not bool(infinite))
        self.settingsChanged.emit()

    def _refresh_history_button(self):
        """按已抓名单条数刷新清除按钮文字与可用状态，无记录时禁用。"""

        try:
            count = len(self.service.verified_history_snapshot())
        except (AttributeError, TypeError):
            count = 0
        self.clear_history_button.setText(
            f"清除已抓可用包记录（{count} 条）" if count else "清除已抓可用包记录"
        )
        self.clear_history_button.setEnabled(count > 0)

    def _build_password_options(self, parent, root, settings):
        """创建在线密码验证的独立设置分组；这里只保存字典路径，不运行验证。"""

        card, layout = create_capture_card(parent, "猜密码设置", "这是会修改路由器无线/网络配置的高风险功能。字典路径只保存位置，执行前必须再次确认并完成备份。")
        self.password_dictionary = QLineEdit(card)
        self.password_dictionary.setObjectName("captureLineEdit")
        self.password_dictionary.setPlaceholderText("选择密码字典文件")
        self.password_dictionary_button = create_page_icon_button(
            card,
            ":/icons/images/icons/cil-file.png",
            "选择 Windows 本地密码字典文件。",
        )
        layout.addLayout(create_path_row(card, "字典路径", self.password_dictionary, self.password_dictionary_button, "每行一个候选密码；不会写入普通日志。"))
        root.addWidget(card)
        self.password_dictionary.setText(self._display_local_path(settings.get("password_dictionary", "")))
        self.password_dictionary.editingFinished.connect(self.settingsChanged)
        self.password_dictionary_button.clicked.connect(
            lambda: self.resource_picker.choose_password_dictionary(self.password_dictionary)
        )

    def _request(self, action):
        """把设置分组动作转发给页面主线程协调器。"""

        self.actionRequested.emit(action)

    def _credential_settings(self):
        """返回 Windows 凭据键所需的非敏感连接字段。"""

        return {
            "host": self.connection.host.text().strip(),
            "port": self.connection.port.value(),
            "user": self.connection.user.text().strip(),
            "remember_password": self.connection.remember_password.isChecked(),
        }

    def _load_saved_password(self):
        """按当前地址加载 Windows 凭据；失败时保留空密码并显示原因。"""

        try:
            password = self.service.load_saved_openwrt_password(
                self._credential_settings()
            )
        except OSError as exc:
            password = ""
            if self.info_panel is not None:
                self.info_panel.append_info(f"读取 Windows 保存的路由器密码失败：{exc}", "error")
        self.connection.password.setText(password)

    def _sync_saved_password(self):
        """记住密码开关或设备身份变化后更新 Windows 凭据。"""

        settings = self._credential_settings()
        try:
            if settings["remember_password"]:
                if not self.connection.password.text():
                    self._load_saved_password()
                self.service.save_openwrt_password_preference(settings)
            else:
                self.service.forget_saved_openwrt_password(settings)
        except OSError as exc:
            if self.info_panel is not None:
                self.info_panel.append_info(f"更新 Windows 路由器密码凭据失败：{exc}", "error")
        self.settingsChanged.emit()

    def _reload_saved_password_for_identity(self):
        """地址、端口或用户变化时只加载对应凭据，不能复制旧设备密码。"""

        self.connection.password.clear()
        self.service.set_openwrt_password("")
        if self.connection.remember_password.isChecked():
            self._load_saved_password()
        self.settingsChanged.emit()

    def _display_local_path(self, value):
        """将配置中的便携本地路径解析为界面绝对路径；空值保持为空。"""

        if not str(value or "").strip():
            return ""
        return str(self.resource_picker.settings_manager.resolve_path(value))

    def _normalize_output_dir(self):
        """规范化手工输入并回显最终绝对目录，然后请求保存配置。"""

        normalized = self.resource_picker.settings_manager.normalized_output_dir(
            self.output_dir.text()
        )
        self.output_dir.setText(str(normalized))
        self.settingsChanged.emit()

    def collect_settings(self):
        """返回当前页面可落盘设置，明确不包含密码。"""

        result = self.connection.collect()
        result.update({
            "output_dir": self.output_dir.text().strip(),
            "refresh_seconds": self.refresh_seconds.value(),
            "handshake_rounds": self.handshake_rounds.value(),
            "handshake_rounds_infinite": self.handshake_rounds_infinite.isChecked(),
            "keep_raw_capture": self.keep_raw.isChecked(),
            "generate_22000": self.generate_22000.isChecked(),
            "auto_open_dir": self.auto_open.isChecked(),
            "active_deauth": self.active_deauth.isChecked(),
            "password_dictionary": self.password_dictionary.text().strip(),
            "enabled_features": self.dependencies.enabled_features(),
        })
        return result

    def apply_snapshot(self, snapshot):
        """刷新连接、设备和依赖显示。"""

        scroll_bar = self.scroll_area.verticalScrollBar()
        scroll_position = scroll_bar.value()
        connected = snapshot.connection_state.value == "connected"
        self.connection.set_connection_state(snapshot.connection_state.value)
        if (
            snapshot.connection_state.value in {"disconnected", "failed"}
        ):
            if self.connection.remember_password.isChecked():
                self._load_saved_password()
            else:
                self.connection.password.clear()
        self.dependencies.set_connected(connected)
        self.dependencies.set_busy(snapshot.task_state not in {"idle", "failed"})
        self.device_status.apply_snapshot(snapshot)
        self.dependencies.apply_snapshot(snapshot)
        # 名单条数变化（记/清）时同步按钮文字与可用状态。
        self._refresh_history_button()
        # 控件启用状态和设备信息会触发布局重算；下一轮事件循环恢复用户原滚动位置。
        QTimer.singleShot(
            0,
            lambda value=scroll_position, bar=scroll_bar: bar.setValue(value),
        )

    def _apply_snapshot(self, snapshot):
        """服务信号适配槽，保持 Qt 回调名称清晰。"""

        self.apply_snapshot(snapshot)
