"""信号设置入口和公共中继表格，真实操作委托常驻服务。"""
from collections import Counter
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QGridLayout, QHBoxLayout, QHeaderView, QPushButton, QTableWidget, QTableWidgetItem, QWidget
from modules.common_widgets.collapsible_section import CollapsibleSection
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.common_widgets.spaced_item_delegate import SpacedItemDelegate, minimum_row_height
from modules.common_widgets.resizable_list_panel import ResizableListPanel
from modules.common_widgets.spin_box import CommonSpinBox
from modules.capture_services.privacy_mask import mask_text
from modules.main_pages.page_action_buttons import create_page_text_button
from modules.ui_scale_manager import UiScaleManager
from .signal_setup_forms import hint


def radio_choices(device_radios, rows):
    """合并实际网卡与配置清单；频段冲突保留未知，不按 radio 编号推断。"""
    bands = {}
    aliases = {"2g": "2.4G", "2.4G": "2.4G", "5g": "5G", "5G": "5G",
               "6g": "6G", "6G": "6G"}
    for radio in device_radios:
        bands[radio.name] = {aliases[b] for b in radio.bands if b in aliases}
    row_bands = {}
    for row in rows:
        if row.radio:
            row_bands.setdefault(row.radio, set())
            if row.band in aliases:
                row_bands[row.radio].add(aliases[row.band])
    for name, configured in row_bands.items():
        if name not in bands or not bands[name]:
            bands[name] = configured
        elif configured and not configured.issubset(bands[name]):
            bands[name] = set()
    return tuple((name, " / ".join(b for b in ("2.4G", "5G", "6G") if b in values)
                  or "未知频段") for name, values in bands.items())


class SignalSetupPanels:
    """页面持有的轻量协调器；远程任务经常驻服务执行，不保存密码草稿。"""
    def __init__(self, page):
        self.page = page
        self._dialogs = set()
        self._radio_key = None
        self.radio_buttons = {}
        self._networks = ()
        self.setup = getattr(page.service, "setup", None)
        self.actions = None
        self._owner = getattr(page.service, "owner", None)
        self._owner_signal = getattr(self._owner, "openwrtSnapshotChanged", None)
        self.transmit_section = CollapsibleSection("发射信号", parent=page.content)
        self.radios_area = QWidget(self.transmit_section)
        self.radios_layout = QGridLayout(self.radios_area)
        UiScaleManager.for_widget(page).bind_layout(self.radios_layout, margins=(0, 0, 0, 0), spacing=8)
        self.radios_layout.setColumnStretch(2, 1)
        self.transmit_section.addWidget(self.radios_area)
        self.radio_hint = hint("登录并读取无线配置后，按实际无线网卡显示新增按钮。", self.transmit_section)
        self.transmit_section.addWidget(self.radio_hint)
        self.relay_section = CollapsibleSection("无线中继", parent=page.content)
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.scan_button = create_page_text_button(page, "扫描信号", "读取无线网卡实际发现的上级 Wi-Fi。")
        self.scan_button.setEnabled(False)
        UiScaleManager.for_widget(page).bind_metrics(self.scan_button, fixed_height=28)
        toolbar.addWidget(self.scan_button)
        toolbar.addWidget(hint("扫描时间", self.relay_section))
        self.scan_seconds = CommonSpinBox(self.relay_section)
        self.scan_seconds.setRange(5, 120)
        self.scan_seconds.setValue(10)
        self.scan_seconds.setSuffix(" 秒")
        self.scan_seconds.setToolTip("每轮在运行中的无线网卡上扫描；不会启用监听模式。")
        toolbar.addWidget(self.scan_seconds)
        toolbar.addStretch(1)
        self.relay_section.addLayout(toolbar)
        self.table = QTableWidget(0, 7, self.relay_section)
        self.table.setObjectName("captureAccessPointTable")
        self.table.setHorizontalHeaderLabels(("信号名称", "接入点地址", "频段", "信道", "强度", "加密", "操作"))
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setItemDelegate(SpacedItemDelegate(self.table, show_focus_rect=False))
        self.table.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self.table))
        self.table.setHorizontalScrollBar(AutoHideScrollBar(Qt.Horizontal, self.table))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.table.setColumnWidth(0, UiScaleManager.for_widget(page).px(210))
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Interactive)
        self.table.setColumnWidth(1, UiScaleManager.for_widget(page).px(170))
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Fixed)
        self.table.setColumnWidth(6, UiScaleManager.for_widget(page).px(120))
        self.table.horizontalHeader().setMinimumSectionSize(35)
        self.table_panel = ResizableListPanel(self.table, self.relay_section, height=330, minimum_height=230)
        self.relay_section.addWidget(self.table_panel)
        self.empty_hint = hint("扫描后在这里选择信号，点击“加入网络”输入密码。", self.relay_section)
        self.relay_section.addWidget(self.empty_hint)
        self.environment_hint = hint("登录后自动检测无线设置环境。", self.transmit_section)
        self.transmit_section.addWidget(self.environment_hint)
        self.check_button = create_page_text_button(page, "检测无线组件", "读取实际组件和无线能力，不替换现有无线软件。")
        self.check_button.clicked.connect(self._check_or_install)
        self.transmit_section.addWidget(self.check_button)
        if self.setup is not None:
            from .signal_setup_actions import SignalSetupActions
            self.actions = SignalSetupActions(self, self.setup)
            self.scan_button.clicked.connect(self._scan)
            self.setup.snapshotChanged.connect(self._setup_changed)
            self.setup.enable()
            self._setup_changed(self.setup.snapshot)
        if self._owner_signal is not None:
            self._owner_signal.connect(self._device_changed)

    def _setup_changed(self, state):
        """常驻状态回放不读设备，不重建已有扫描结果。"""
        self.environment_hint.setText(state.detail)
        env = state.environment
        self.check_button.setText("安装缺少组件" if env and env.missing else "重新检测无线组件")
        if state.networks != self._networks:
            self._set_networks(state.networks)
        if env and env.ready and not self.radio_buttons:
            from types import SimpleNamespace
            radios = tuple(SimpleNamespace(name=r["name"], bands=(r.get("band", ""),)) for r in env.data["radios"])
            # Normal inventory supplies radios; fall back to detected configuration only.
            self._detected_radios = radios
        self.apply_snapshot(self.page.service.snapshot)

    def _check_or_install(self):
        """安装前展示这次检测的真实缺项，用户确认后才写入设备。"""
        if self.setup is None:
            return
        env = self.setup.snapshot.environment
        if env and env.missing:
            from modules.common_widgets.common_dialogs import ConfirmDialog
            message = "仅安装以下缺少的组件：\n\n" + "、".join(env.missing) + "\n\n保留现有无线认证软件和驱动。安装计划若要求替换或升级已有包将停止。路由器不能联网时可由本机代下载。安装后必要时重新加载管理服务，网页可能需要重新登录，无线配置保持原样。"
            if ConfirmDialog("补充无线组件", message, self.page, yes_text="安装", no_text="取消").exec() == ConfirmDialog.Accepted:
                self.setup.install(env.missing)
        else:
            self.setup.check()

    def _scan(self):
        if self.setup.active:
            self.setup.cancel()
        elif not self.setup.scan(self.scan_seconds.value()):
            self.empty_hint.setText("扫描未开始，请等待其他任务结束并检查连接。")
            self.empty_hint.show()

    def _device_changed(self, _snapshot):
        """设备快照改变时更新入口，不执行额外读取。"""
        self.apply_snapshot(self.page.service.snapshot)

    def apply_snapshot(self, snapshot):
        """依照设备和任务状态复用按钮；断连清空旧设备的编辑上下文。"""
        owner_snapshot = getattr(self._owner, "openwrt_snapshot", None)
        device = getattr(owner_snapshot, "device", None)
        radios = (getattr(device, "radios", ()) or getattr(self, "_detected_radios", ())) if snapshot.connected else ()
        rows = snapshot.inventory.rows if snapshot.connected else ()
        choices = radio_choices(radios, rows)
        if choices != self._radio_key:
            self._radio_key = choices
            for button in self.radio_buttons.values():
                self.radios_layout.removeWidget(button)
                button.hide()
                button.deleteLater()
            self.radio_buttons.clear()
            counts = Counter(band for _name, band in choices)
            for index, (name, band) in enumerate(choices):
                text = "新增" + band + "信号"
                if counts[band] > 1 or band == "未知频段":
                    text += " · " + name
                button = create_page_text_button(self.page, text,
                    "在此无线网卡上新增发射信号；设置按设备能力提供。")
                UiScaleManager.for_widget(self.page).bind_metrics(button, min_height=30)
                button.clicked.connect(lambda _checked=False, n=name, b=band: self.add_access_point(n, b))
                self.radios_layout.addWidget(button, index // 2, index % 2)
                self.radio_buttons[name] = button
        ready = bool(snapshot.connected and not snapshot.busy and not snapshot.stale)
        if self.setup is not None:
            env = self.setup.snapshot.environment
            ready = ready and bool(env and env.ready)
        for button in self.radio_buttons.values():
            button.setEnabled(ready)
        self.radio_hint.setVisible(not choices)
        self.scan_seconds.setEnabled(not snapshot.busy)
        self._sync_network_actions(ready)
        if self.setup is not None:
            scanning = self.setup.active and self.setup.snapshot.action == "scan"
            self.scan_button.setEnabled(ready or scanning)
            self.scan_button.setText("停止扫描" if scanning else "扫描信号")
            self.check_button.setEnabled(snapshot.connected and not snapshot.busy)
        if not snapshot.connected:
            self._set_networks(())
            if self.actions is not None and self.actions.pending:
                self.setup.cancel()
                self.actions.pending = None
            for dialog in tuple(self._dialogs):
                dialog._busy = False
            self.close_dialogs()

    def _sync_network_actions(self, ready):
        """仅同步表格按钮，不重建扫描行、不丢失选择。"""
        for index in range(self.table.rowCount()):
            button = self.table.cellWidget(index, 6)
            if button is not None:
                button.setEnabled(ready and not getattr(self._networks[index], "reason", ""))

    def show_preview_networks(self, networks):
        """独立演示窗口专用数据入口；真实页面禁止把示例当扫描结果。"""
        if not self.page.property("wirelessSetupDemo"):
            raise ValueError("Example networks are only allowed in the preview window")
        self._set_networks(networks)

    def _set_networks(self, networks):
        """用真实结果更新表格，不把示例接入正式页面。"""
        self._networks = tuple(networks)[:1024]
        self.table.setRowCount(len(self._networks))
        scale = UiScaleManager.for_widget(self.page)
        for index, network in enumerate(self._networks):
            values = (network.ssid or "隐藏网络", network.bssid, network.band, str(network.channel),
                      str(network.power) + " dBm" if network.power is not None else "未知",
                      {"psk2": "WPA2", "sae": "WPA3", "sae-mixed": "WPA2 / WPA3", "none": "开放网络"}.get(network.encryption, network.encryption or "不支持"))
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(getattr(network, "reason", "") or ("网卡：" + getattr(network, "radio", "") + " · 接入点：" + getattr(network, "bssid", "")))
                item.setTextAlignment(Qt.AlignVCenter | (Qt.AlignLeft if column == 0 else Qt.AlignHCenter))
                self.table.setItem(index, column, item)
            button = QPushButton("加入网络", self.table)
            button.setObjectName("captureSecondaryButton")
            button.setAutoDefault(False)
            scale.bind_metrics(button, min_width=82)
            button.setToolTip(getattr(network, "reason", "") or "输入密码并实际验证无线连接。")
            button.clicked.connect(lambda _checked=False, target=network: self.join_network(target))
            cell = QWidget(self.table)
            cell_layout = QHBoxLayout(cell)
            scale.bind_layout(cell_layout, margins=(6, 3, 6, 3), spacing=0)
            cell_layout.addWidget(button)
            self.table.setCellWidget(index, 6, cell)
            button.ensurePolished()
            self.table.setRowHeight(index, max(minimum_row_height(self.table), scale.px(46),
                                               button.sizeHint().height() + scale.px(6)))
        self.empty_hint.setVisible(not self._networks)
        self.refresh_privacy()
        
    def refresh_privacy(self):
        """演示表格同样遵守页面名称隐藏和全局隐私开关。"""
        masked = self.page._mask_names or bool(self.page._privacy and self.page._privacy.enabled)
        for index, network in enumerate(self._networks):
            item = self.table.item(index, 0)
            if item is not None:
                item.setText(mask_text(network.ssid or "隐藏网络", masked))
            address = self.table.item(index, 1)
            if address is not None:
                private = bool(self.page._privacy and self.page._privacy.enabled)
                address.setText(mask_text(network.bssid, private))
                detail = getattr(network, "reason", "") or ("网卡：" + getattr(network, "radio", "") + " · 接入点：" + mask_text(network.bssid, private))
                for column in range(6):
                    self.table.item(index, column).setToolTip(detail)

    def _show(self, dialog):
        """非阻塞打开有所属的弹窗；关闭后解除引用并销毁。"""
        self._dialogs.add(dialog)
        dialog.finished.connect(lambda _result, d=dialog: self._release(d))
        dialog.open()

    def _release(self, dialog):
        """回收一次性窗口，密码由弹窗关闭路径清空。"""
        self._dialogs.discard(dialog)
        dialog.deleteLater()

    def add_access_point(self, radio_name, band):
        """打开新增发射设置；检测未就绪时不允许保存。"""
        if self.actions is not None:
            return self.actions.access_point(radio_name, band)
        from .signal_setup_dialogs import AccessPointSetupDialog
        self._show(AccessPointSetupDialog(radio_name, band, self.page))

    def edit(self, row):
        """新增和编辑按信号用途复用同一套弹窗，未知模式拒绝。"""
        if self.actions is not None:
            return self.actions.edit(row)
        from .signal_setup_dialogs import AccessPointSetupDialog, RelaySetupDialog
        if row.mode == "ap":
            self._show(AccessPointSetupDialog(row.radio, self.page._band_text(row).split(" · ")[0],
                                              self.page, row=row))
        elif row.mode == "sta":
            self._show(RelaySetupDialog(row.ssid, self.page, radio_name=row.radio, row=row))

    def join_network(self, network):
        """正式线路先验证再打开详情；隔离示例服务只允许预览。"""
        if self.actions is not None:
            return self.actions.join(network)
        from .signal_setup_dialogs import RelayPasswordDialog, RelaySetupDialog
        dialog = RelayPasswordDialog(network.ssid, self.page)
        dialog.preview_button.show()

        def preview_details():
            details = RelaySetupDialog(network.ssid, self.page, password=dialog.password.edit.text())
            dialog.reject()
            self._show(details)

        dialog.previewRequested.connect(preview_details)
        self._show(dialog)

    def close_dialogs(self):
        """清理本页全部编辑上下文，忙碌窗口等待后台恢复。"""
        for dialog in tuple(self._dialogs):
            dialog.reject()

    def dispose(self):
        """释放订阅和弹窗；正在验证的本页操作请求取消并由服务恢复。"""
        if self.actions is not None:
            self.actions.dispose()
            self.actions.deleteLater()
        if self.setup is not None:
            self.setup.snapshotChanged.disconnect(self._setup_changed)
        for dialog in tuple(self._dialogs):
            dialog._busy = False
        self.close_dialogs()
        if self._owner_signal is not None:
            self._owner_signal.disconnect(self._device_changed)
