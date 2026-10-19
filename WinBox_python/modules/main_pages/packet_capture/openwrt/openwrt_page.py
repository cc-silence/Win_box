"""OpenWrt 远程抓包、登录与路由器信号管理容器。"""

from PySide6.QtCore import Signal
from modules.ui_scale_manager import UiScaleManager
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QSplitter, QTabWidget, QVBoxLayout, QWidget

from modules.common_widgets.common_dialogs import ConfirmDialog
from modules.common_widgets.action_scroll_area import ActionScrollArea
from .access_point_table import AccessPointTable
from .capture_settings_page import CaptureSettingsPage
from .capture_tool_panel import CaptureToolPanel
from .router_login_page import RouterLoginPage
from .task_progress import CaptureTaskProgress
from .wps_dialog import AdvancedWpsDialog
from .router_signal_page import RouterSignalPage


class OpenWrtCapturePage(QWidget):
    """“常规抓包”页面：共享 AP 表、进度条和右侧工具栏。

    页面只发出 actionRequested；后端动作统一由 OpenWrtPage/CaptureService 处理。
    """

    actionRequested = Signal(str)
    advancedWpsRequested = Signal()
    columnWidthsChanged = Signal(object)
    settingsChanged = Signal()

    def __init__(self, service, settings, info_panel=None, parent=None):
        super().__init__(parent)
        self.service = service
        self.info_panel = info_panel
        self.settings = settings
        self.setObjectName("openwrtCaptureWorkPage")
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 4, 0)
        root.setSpacing(8)
        left_splitter = QSplitter(Qt.Vertical, self)
        left_splitter.setObjectName("captureContentSplitter")
        left_splitter.setChildrenCollapsible(False)
        left_splitter.setHandleWidth(5)
        upper_panel = QWidget(left_splitter)
        upper_panel.setObjectName("openwrtCaptureUpperPanel")
        upper_layout = QVBoxLayout(upper_panel)
        upper_layout.setContentsMargins(0, 0, 0, 0)
        # 表格使用 QSplitter 分配的高度，进度条固定在
        # 表格区最下方，不随表格行数上下漂移。
        upper_layout.setSpacing(0)
        self.access_points = AccessPointTable(upper_panel)
        self.access_points.set_column_widths(settings.get("access_point_column_widths", []))
        self.access_points.set_masked(
            bool(settings.get("mask_bssid_column", False)),
            bool(settings.get("mask_ssid_column", False)),
            notify=False,
        )
        self.access_points.maskingChanged.connect(self._on_masking_changed)
        self.access_points.maskingChanged.connect(self._sync_display_privacy)
        self.access_points.privacyDisplayChanged.connect(self._sync_display_privacy)
        self.progress = CaptureTaskProgress(upper_panel)
        self.access_points.setSizeAdjustPolicy(AccessPointTable.AdjustToContents)
        upper_layout.addWidget(self.access_points, 1)
        upper_layout.addWidget(self.progress)
        left_splitter.addWidget(upper_panel)
        if info_panel is not None:
            # 用户可拖动中间手柄调整信息窗口高度，信息窗口始终保持在最下方。
            left_splitter.addWidget(info_panel)
            left_splitter.setStretchFactor(0, 3)
            left_splitter.setStretchFactor(1, 1)
            left_splitter.setSizes([390, 170])
        root.addWidget(left_splitter, 3)
        self.tools = CaptureToolPanel(settings, self)
        # 右侧只承担快速操作，固定为窄栏；详细设置仍放在“设置”页面。
        self.tools_scroll = ActionScrollArea(self.tools, self)
        root.addWidget(self.tools_scroll)
        self.access_points.selectionChangedByUser.connect(self._selection_changed)
        self.access_points.clearStatusRequested.connect(self.service.clear_verified_result)
        self.access_points.columnWidthsChanged.connect(self.columnWidthsChanged)
        from .signal_list_export import SignalListExportController
        self.signal_export = SignalListExportController(self)
        self.tools.actionRequested.connect(self._handle_tool_action)
        self.tools.advancedWpsRequested.connect(self.advancedWpsRequested)
        service.openwrtSnapshotChanged.connect(self.apply_snapshot)
        self.apply_snapshot(service.openwrt_snapshot)

    def _handle_tool_action(self, action):
        """本机导出由独立控制器处理，其他动作仍走原业务入口。"""
        if action == "export_signals":
            self.signal_export.export()
        else:
            self.actionRequested.emit(action)

    def _sync_display_privacy(self):
        if not hasattr(self, "progress"):
            return
        masker = self.access_points.local_masker()
        self.progress.title_label.set_local_masker(masker)
        self.progress.progress_bar.set_local_masker(masker)
        if self.info_panel is not None:
            self.info_panel.set_local_masker(masker)

    def _selection_changed(self, bssids):
        """把 AP 选择交给常驻服务，多个功能共用同一集合。"""

        self.service.set_openwrt_selected_bssids(bssids)

    def _on_masking_changed(self):
        """掩码变化只触发保存；当次任务沿用启动时设置，表格即时生效。"""

        self.settingsChanged.emit()

    def apply_snapshot(self, snapshot):
        """从常驻快照刷新表格、进度和动作状态。"""

        self.access_points.set_access_points(snapshot.access_points)
        self.signal_export.set_has_points(snapshot.access_points)
        self._sync_display_privacy()
        # 仅握手类任务进行中才点亮“正在抓包”行；其它任务或空闲一律清空，
        # 即使快照残留旧值也不显示，避免绿行与任务状态脱节。
        capturing = ()
        if (snapshot.task_state in {"starting", "capturing", "stopping"}
                and snapshot.task_type.value == "handshake"):
            capturing = tuple(snapshot.capturing_bssids or ())
        self.access_points.set_capturing_bssids(capturing)
        self.progress.apply_progress(snapshot.progress, snapshot.task_state)
        enabled = {
            "scan": False,
            "handshake": False,
            "pmkid": False,
            "wps": False,
            "password": False,
        }
        for item in snapshot.dependencies:
            if item.key in enabled:
                enabled[item.key] = item.state.value == "ready"
        connected = snapshot.connection_state.value == "connected"
        self.tools.set_action_availability(
            connected,
            snapshot.task_state not in {"idle", "failed"},
            enabled,
            snapshot.task_type.value,
            snapshot.task_state,
            snapshot.pause_state,
        )
        # 会话里一旦有已验证的可用产物（可跑包 CAP/22000），就把取结果入口置绿；
        # 多目标任务中途已有目标出可用包时靠会话级标记提前变绿，不用等任务结束；
        # 断开连接后快照清空，颜色自动恢复。
        self.tools.set_result_available(
            snapshot.has_verified_result
            or any(artifact.verified for artifact in snapshot.artifacts)
        )

    def show_advanced_wps(self):
        """在主线程显示高级 Pin 参数弹窗，不启动远程任务。

        确认后先把弹窗参数写回配置并保存（下次直接用），再发动作启动任务。
        """

        defaults = self.settings.get("wps_defaults", {}) if isinstance(self.settings, dict) else {}
        dialog = AdvancedWpsDialog(defaults, self)
        if dialog.exec():
            if isinstance(self.settings, dict):
                self.settings["wps_defaults"] = dialog.get_settings()
                self.settingsChanged.emit()
            self.actionRequested.emit("advanced_wps_confirmed")


class OpenWrtPage(QWidget):
    """OpenWrt 四个顶层标签容器，业务分别由独立页面处理。

    参数：service 是 ResidentRuntime 持有的常驻服务；settings 是标准化配置。
    返回值：无。副作用：创建页面控件并订阅服务快照，不执行远程命令。
    """

    actionRequested = Signal(str)
    settingsChanged = Signal()

    def __init__(self, service, settings, info_panel=None, settings_info_panel=None, parent=None, signal_info_panel=None, file_info_panel=None):
        super().__init__(parent)
        self.service = service
        self.setObjectName("openwrtCapturePage")
        self.settings = settings
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("openwrtCaptureTabs")
        self.login_page = RouterLoginPage(
            service,
            settings,
            settings_info_panel,
            self.tabs,
        )
        self.capture_page = OpenWrtCapturePage(service, settings, info_panel, self.tabs)
        self.settings_page = CaptureSettingsPage(
            service,
            settings,
            self.tabs,
        )
        self.signal_page = RouterSignalPage(service.router_signals, signal_info_panel, self.tabs)
        self.tabs.addTab(self.login_page, "路由器登录")
        self.tabs.addTab(self.signal_page, "信号管理")
        from .router_files_page import RouterFilesPage
        self.files_page=RouterFilesPage(service.router_management,file_info_panel,self.tabs)
        self.tabs.addTab(self.capture_page, "抓包")
        self.tabs.addTab(self.settings_page, "抓包设置")
        self.tabs.addTab(self.files_page,"\u6587\u4ef6\u7ba1\u7406")
        from .router_terminal_page import RouterTerminalPage
        self.terminal_page=RouterTerminalPage(service.router_terminal,self.tabs)
        self.tabs.addTab(self.terminal_page,"路由器终端")
        self.files_page.terminalRequested.connect(self._open_terminal_path)
        # 每次进入路由器抓包都先停在路由器登录，方便用户直接登录；页内切换仍会记住位置。
        self.tabs.setCurrentIndex(0)
        root.addWidget(self.tabs)
        self.capture_page.actionRequested.connect(self.actionRequested)
        self.capture_page.settingsChanged.connect(self.settingsChanged)
        self.capture_page.columnWidthsChanged.connect(self._column_widths_changed)
        self.capture_page.advancedWpsRequested.connect(self._on_advanced_wps_requested)
        self.login_page.actionRequested.connect(self.actionRequested)
        self.login_page.settingsChanged.connect(self.settingsChanged)
        self.settings_page.actionRequested.connect(self.actionRequested)
        self.settings_page.settingsChanged.connect(self.settingsChanged)
        self.signal_page.loginRequested.connect(lambda: self.tabs.setCurrentIndex(0))
        self.tabs.currentChanged.connect(self._tab_changed)

    def _tab_changed(self, index):
        """内部标签切换只触发保存；每次进入默认回登录，不再记忆位置。"""

        if self.tabs.widget(index) is self.files_page:self.files_page.enter()
        if self.tabs.widget(index) is self.terminal_page:self.terminal_page.enter()
        self.settingsChanged.emit()

    def _open_terminal_path(self,path,script):
        if self.terminal_page.open_path(path,script):
            self.tabs.setCurrentWidget(self.terminal_page)

    def _on_advanced_wps_requested(self):
        """高级 PIN 入口先过依赖门禁；缺依赖弹窗指引去登录页。"""

        for item in self.service.openwrt_snapshot.dependencies:
            if item.key == "wps" and item.state.value == "missing":
                packages = "、".join(item.missing_packages or ()) or "对应软件包"
                if ConfirmDialog(
                    "WPS 缺少依赖",
                    f"WPS 需要依赖：{packages}。\n\n请到“路由器登录”页安装依赖后再试。",
                    self,
                    yes_text="去登录页安装",
                    no_text="取消",
                ).exec() == ConfirmDialog.Accepted:
                    self.tabs.setCurrentIndex(0)
                return
        self.capture_page.show_advanced_wps()

    def _column_widths_changed(self, widths):
        """保存用户拖动后的 AP 表列宽，页面重建后继续沿用。"""

        self.settings["access_point_column_widths"] = list(widths)
        self.settingsChanged.emit()

    def collect_settings(self):
        """收集抓包设置页的普通字段，保留没有独立控件的安全偏好。

        返回值不含 SSH 密码。`skip_scan_confirmation` 等由确认流程写入、没有独立控件
        的字段必须从当前配置继承，不能因一次页面保存被意外重置。
        """

        data = dict(self.settings)
        data.update(self.settings_page.collect_settings())
        data.update(self.login_page.collect_settings())
        data.update(self.capture_page.tools.collect_settings())
        data.update(self.capture_page.access_points.mask_state())
        return data

    def set_light_theme(self, enabled):
        """由父页面统一切换主题；具体颜色由页面 QSS 负责。"""
        self.files_page.set_light_theme(enabled)
        self.terminal_page.set_light_theme(enabled)
        self.login_page.compatible_tools.set_light_theme(enabled)
        self.login_page.common_tools.set_light_theme(enabled)

        return None


    def connection_settings(self):
        """返回页面当前 SSH 和普通配置，明确不包含密码。"""

        return self.collect_settings()

    def apply_scale(self):
        """由父页面统一触发 Qt 布局重算。"""

        self.terminal_page.apply_theme()
        self.updateGeometry()

    def has_background_activity(self):
        """返回服务是否有正在执行的抓包任务。"""

        return self.service.is_busy or self.service.router_terminal.active

    def dispose(self):
        """页面释放前断开服务快照信号。"""

        self.capture_page.signal_export.dispose()
        try:
            self.files_page.dispose()
            self.terminal_page.dispose()
            self.login_page.compatible_tools.dispose()
            self.login_page.common_tools.dispose()
            self.signal_page.dispose()
            self.service.openwrtSnapshotChanged.disconnect(self.capture_page.apply_snapshot)
            self.service.openwrtSnapshotChanged.disconnect(self.settings_page._apply_snapshot)
            self.service.openwrtSnapshotChanged.disconnect(self.login_page._apply_snapshot)
        except (RuntimeError, TypeError):
            pass
