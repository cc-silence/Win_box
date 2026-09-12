"""OpenWrt 抓包设置页。"""

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget

from modules.main_pages.page_action_buttons import create_page_icon_button
from modules.main_pages.packet_capture.ui_helpers import create_capture_card, create_form_row, create_path_row
from .resource_picker import OpenWrtResourcePicker
from modules.capture_services.openwrt.hcx_capabilities import SUPPORT_NOTE


class CaptureSettingsPage(QWidget):
    """纯抓包策略与字典设置页；连接、设备与依赖已搬到路由器登录页。

    参数：service 是业务服务；settings 是标准化 OpenWrt 配置。页面只收集设置，
    不执行 SSH、opkg、UCI 或无线命令。本页不再需要信息窗口。
    """

    settingsChanged = Signal()
    actionRequested = Signal(str)

    def __init__(self, service, settings, parent=None):
        super().__init__(parent)
        self.service = service
        self._dictionary_job = None
        self._disposed = False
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
        self.pmkid_idle_seconds = QSpinBox(card)
        self.pmkid_idle_seconds.setObjectName("captureSpinBox")
        self.pmkid_idle_seconds.setRange(0, 3600)
        self.pmkid_idle_seconds.setSuffix(" 秒")
        self.pmkid_idle_seconds.setSpecialValueText("关闭")
        self.pmkid_idle_seconds.setToolTip(
            "仅 PMKID 任务使用。本任务包文件大小连续这么久不变，按无进展结束，"
            "提前收工不等满时长（默认 180 秒）。\n"
            "设为 0 关闭该功能，每次都跑满单目标超时。计时从第一次见到数据开始，"
            "全程没数据则跑满全程不断言失败。"
        )
        self.handshake_rounds = QSpinBox(card)
        self.handshake_rounds.setObjectName("captureSpinBox")
        self.handshake_rounds.setRange(1, 99)
        self.handshake_rounds.setSuffix(" 轮")
        self.handshake_rounds.setToolTip(
            "多目标定向抓包时，对每个未出可跑包结果的目标重复抓取的轮数，范围 1-99，默认 3 轮。\n"
            "勾选“无限循环”后忽略该数字；已完成目标跳过，连续两轮完整等待后目标内容相同则停止重复。\n"
            "轮数越多耗时越长；建议保持默认。"
        )
        self.handshake_rounds_infinite = QCheckBox("无限循环（无进展时结束）", card)
        self.handshake_rounds_infinite.setObjectName("captureCheckBox")
        self.handshake_rounds_infinite.setToolTip(
            "勾选后不限制轮数；手动停止、目标完成、连续两轮完整等待后内容相同，或无法判断内容进展时结束。\n"
            "工具、准备或保存失败不重复尝试；每目标等待时间仍按单目标超时执行。\n"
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
            "PMKID 原始包是全面证据，不受该开关影响，始终保留。"
        )
        self.generate_22000 = QCheckBox("生成 Hashcat 22000", card)
        self.generate_22000.setObjectName("captureCheckBox")
        self.generate_22000.setToolTip(
            "定向抓包抓到可跑包组合时，顺手生成 Hashcat 能直接跑的 22000 文件"
            "（M1+M2、M2+M3 或单 PMKID 组合）。\n"
            "隐藏 Wi-Fi 没有信号名、做不出 22000，会明说原因。\n"
            "PMKID 按扫描到的信号名逐个转换，同样受该开关控制。建议保持开启。"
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
        self.pmkid_beacon = QCheckBox("PMKID 主动发射（默认关闭）", card)
        self.pmkid_beacon.setObjectName("captureCheckBox")
        self.pmkid_beacon.setToolTip(
            "仅 PMKID 任务使用，表示允许主动 beacon；默认关闭，要求被动监听。\n"
            "开启后仍需当次确认；6.2.4 全局发射开放/隐藏及采集 ESSID 的信标，"
            "关闭 AP/客户端交互，不发送去认证；会暴露自身，需注入兼容驱动。\n"
            + SUPPORT_NOTE + "\n目标模式单次最多 32 个 BSSID。"
        )
        self.idle_radio_only = QCheckBox("仅使用空闲网卡", card)
        self.idle_radio_only.setObjectName("captureCheckBox")
        self.idle_radio_only.setToolTip(
            "用于信号扫描、常规握手、PMKID 和 WPS，不用于在线密码验证。\n"
            "开启：只使用整块射频（phy）上没有其他无线接口的网卡；未连接 STA、"
            "AP 和其他 monitor 都算占用。同信道也不借用，不接管、不停用原无线业务；"
            "找不到或无法核实空闲网卡就说明原因并结束。\n"
            "默认关闭以保留现有手动行为：优先空闲，允许原有同信道复用及经确认接管。"
            "需要保护路由器原无线业务时建议开启。\n"
            "此项只限制选卡，不会关闭主动断连、主动发射或 WPS；这些行为仍按各自设置和授权执行。"
        )
        self.auto_parallel_radios = QCheckBox("自动抓包使用多块空闲网卡（默认关闭）", card)
        self.auto_parallel_radios.setObjectName("captureCheckBox")
        self.auto_parallel_radios.setToolTip(
            "仅用于自动常规握手的采集阶段，扫描仍只使用当前所选频段。\n"
            "开启后按实际频段和信道能力，把不同授权目标分配给多块已核实空闲 phy 同时被动采集；"
            "每块一次一个目标，不重复抓同一目标，不接管 AP/STA。\n"
            "只有一块可用时单路执行，无可用网卡或能力未知则说明原因。"
            "各路结果放在本轮/phy 子目录；并行会增加路由器负载，建议默认关闭。\n"
            "不影响手动任务，不并行执行 PMKID、WPS 或密码验证。修改只影响下次启动。"
        )
        layout.addLayout(create_path_row(card, "保存目录", self.output_dir, self.output_dir_button, "选择基础目录后会自动使用其下的 winbox抓包 文件夹；界面显示绝对路径，配置保存为便携路径。"))
        layout.addLayout(create_form_row(card, "刷新间隔", self.refresh_seconds, "同步远端 CSV/PCAPNG 的间隔，范围 1-60 秒。"))
        layout.addLayout(create_form_row(card, "PMKID 无新数据超时", self.pmkid_idle_seconds, "PMKID 包文件大小连续不变这么久就提前结束，范围 0-3600 秒，0 为关闭，默认 180 秒。"))
        layout.addLayout(create_form_row(card, "定向抓包轮数", self.handshake_rounds, "多目标定向抓包的重复轮数，范围 1-99，默认 3 轮；勾选无限循环后忽略该数字。"))
        layout.addWidget(self.handshake_rounds_infinite)
        layout.addWidget(self.keep_raw)
        layout.addWidget(self.generate_22000)
        layout.addWidget(self.auto_open)
        layout.addWidget(self.active_deauth)
        layout.addWidget(self.pmkid_beacon)
        layout.addWidget(self.idle_radio_only)
        layout.addWidget(self.auto_parallel_radios)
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
        self.pmkid_idle_seconds.setValue(int(settings.get("pmkid_idle_timeout_seconds", 180)))
        self.handshake_rounds.setValue(int(settings.get("handshake_rounds", 3)))
        self.handshake_rounds_infinite.setChecked(bool(settings.get("handshake_rounds_infinite", False)))
        # 两种设置互斥：勾选无限循环时轮数输入框禁用，避免用户误以为数字仍生效。
        self.handshake_rounds.setEnabled(not self.handshake_rounds_infinite.isChecked())
        self.keep_raw.setChecked(bool(settings.get("keep_raw_capture", True)))
        self.generate_22000.setChecked(bool(settings.get("generate_22000", True)))
        self.auto_open.setChecked(bool(settings.get("auto_open_dir", True)))
        self.active_deauth.setChecked(bool(settings.get("active_deauth", True)))
        self.pmkid_beacon.setChecked(bool(settings.get("pmkid_active_beacon", False)))
        self.idle_radio_only.setChecked(bool(settings.get("idle_radio_only", False)))
        self.auto_parallel_radios.setChecked(bool(settings.get("auto_parallel_radios", False)))
        self._refresh_history_button()
        self.output_dir.editingFinished.connect(self._normalize_output_dir)
        self.output_dir_button.clicked.connect(lambda: self.resource_picker.choose_output_dir(self.output_dir))
        self.refresh_seconds.lineEdit().editingFinished.connect(self.settingsChanged)
        self.pmkid_idle_seconds.lineEdit().editingFinished.connect(self.settingsChanged)
        self.handshake_rounds.lineEdit().editingFinished.connect(self.settingsChanged)
        self.handshake_rounds_infinite.toggled.connect(self._sync_rounds_enabled)
        for control in (self.keep_raw, self.generate_22000, self.auto_open, self.active_deauth, self.pmkid_beacon, self.idle_radio_only, self.auto_parallel_radios):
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
        self.password_count_label = QLabel(card)
        self.password_count_label.setObjectName("captureDescription")
        layout.addWidget(self.password_count_label)
        root.addWidget(card)
        self.password_dictionary.setText(self._display_local_path(settings.get("password_dictionary", "")))
        self._refresh_dictionary_count()
        self.password_dictionary.textChanged.connect(lambda _text: self._refresh_dictionary_count())
        self.password_dictionary.editingFinished.connect(self.settingsChanged)
        self.password_dictionary_button.clicked.connect(
            lambda: self.resource_picker.choose_password_dictionary(self.password_dictionary)
        )

    def _request(self, action):
        """把设置分组动作转发给页面主线程协调器。"""

        self.actionRequested.emit(action)

    def _display_local_path(self, value):
        """将配置中的便携本地路径解析为界面绝对路径；空值保持为空。"""

        if not str(value or "").strip():
            return ""
        return str(self.resource_picker.settings_manager.resolve_path(value))

    def _refresh_dictionary_count(self):
        """刷新字典候选数说明，文件缺失或为空时如实提示。"""

        from modules.capture_services.dictionary_preview import DictionaryPreview

        if self._disposed:
            return
        if self._dictionary_job is not None:
            self._dictionary_job.cancel.set()
            return
        job = DictionaryPreview(self.password_dictionary.text().strip())
        self._dictionary_job = job
        self.password_count_label.setText("正在统计字典候选数...")
        job.completed.connect(self._dictionary_count_ready, Qt.QueuedConnection)
        self.destroyed.connect(job.cancel.set)
        try:
            job.start()
        except RuntimeError:
            job.text = "无法启动字典统计线程，请稍后重试。"
            self._dictionary_count_ready(job)

    @Slot(object)
    def _dictionary_count_ready(self, job):
        """只显示当前路径对应结果，旧任务结束后处理最新输入。"""
        from shiboken6 import isValid
        if self._disposed or not isValid(self):
            return
        self.destroyed.disconnect(job.cancel.set)
        self._dictionary_job = None
        if job.path != self.password_dictionary.text().strip() or job.cancel.is_set():
            self._refresh_dictionary_count()
        else:
            self.password_count_label.setText(job.text)

    def cancel_preview(self):
        """页面释放时取消统计，已发出的回调不再更新控件。"""
        self._disposed = True
        if self._dictionary_job is not None:
            self._dictionary_job.cancel.set()

    def _normalize_output_dir(self):
        """规范化手工输入并回显最终绝对目录，然后请求保存配置。"""

        normalized = self.resource_picker.settings_manager.normalized_output_dir(
            self.output_dir.text()
        )
        self.output_dir.setText(str(normalized))
        self.settingsChanged.emit()

    def collect_settings(self):
        """返回当前页面可落盘设置，明确不包含密码；SSH 与功能开关由登录页收集。"""

        result = {
            "output_dir": self.output_dir.text().strip(),
            "refresh_seconds": self.refresh_seconds.value(),
            "handshake_rounds": self.handshake_rounds.value(),
            "handshake_rounds_infinite": self.handshake_rounds_infinite.isChecked(),
            "keep_raw_capture": self.keep_raw.isChecked(),
            "generate_22000": self.generate_22000.isChecked(),
            "auto_open_dir": self.auto_open.isChecked(),
            "active_deauth": self.active_deauth.isChecked(),
            "pmkid_active_beacon": self.pmkid_beacon.isChecked(),
            "idle_radio_only": self.idle_radio_only.isChecked(),
            "auto_parallel_radios": self.auto_parallel_radios.isChecked(),
            "pmkid_idle_timeout_seconds": self.pmkid_idle_seconds.value(),
            "password_dictionary": self.password_dictionary.text().strip(),
        }
        return result

    def apply_snapshot(self, snapshot):
        """只刷新名单按钮；连接与设备显示已搬到登录页。"""

        # 名单条数变化（记/清）时同步按钮文字与可用状态。
        self._refresh_history_button()

    def _apply_snapshot(self, snapshot):
        """服务信号适配槽，保持 Qt 回调名称清晰。"""

        self.apply_snapshot(snapshot)
