"""OpenWrt 远程抓包两页容器。"""

from PySide6.QtCore import Signal
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QSplitter, QTabWidget, QVBoxLayout, QWidget

from modules.main_pages.page_action_buttons import create_page_text_button

from .access_point_table import AccessPointTable
from .capture_settings_page import CaptureSettingsPage
from .capture_tool_panel import CaptureToolPanel
from .task_progress import CaptureTaskProgress
from .wps_dialog import AdvancedWpsDialog
from modules.main_pages.page_action_buttons import create_page_text_button


class OpenWrtCapturePage(QWidget):
    """“常规抓包”页面：共享 AP 表、进度条和右侧工具栏。

    页面只发出 actionRequested；后端动作统一由 OpenWrtPage/CaptureService 处理。
    """

    actionRequested = Signal(str)
    advancedWpsRequested = Signal()
    columnWidthsChanged = Signal(object)

    def __init__(self, service, settings, info_panel=None, parent=None):
        super().__init__(parent)
        self.service = service
        self.settings = settings
        self.setObjectName("openwrtCaptureWorkPage")
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        left_splitter = QSplitter(Qt.Vertical, self)
        left_splitter.setObjectName("captureContentSplitter")
        left_splitter.setChildrenCollapsible(False)
        left_splitter.setHandleWidth(5)
        upper_panel = QWidget(left_splitter)
        upper_layout = QVBoxLayout(upper_panel)
        upper_layout.setContentsMargins(0, 0, 0, 0)
        # AP 表和任务状态属于同一块扫描结果区域，保持紧贴，避免表格底部出现
        # 无意义的大块留白后才显示进度条。
        upper_layout.setSpacing(0)
        self.access_points = AccessPointTable(upper_panel)
        self.access_points.set_column_widths(settings.get("access_point_column_widths", []))
        self.progress = CaptureTaskProgress(upper_panel)
        self.access_points.setSizeAdjustPolicy(AccessPointTable.AdjustToContents)
        upper_layout.addWidget(self.access_points)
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
        # 右侧只承担快速操作，固定为窄栏；详细设置仍放在“抓包设置”页面。
        self.tools.setMinimumWidth(176)
        self.tools.setMaximumWidth(186)
        root.addWidget(self.tools, 1)
        self.access_points.selectionChangedByUser.connect(self._selection_changed)
        self.access_points.columnWidthsChanged.connect(self.columnWidthsChanged)
        self.tools.actionRequested.connect(self.actionRequested)
        self.tools.advancedWpsRequested.connect(self.advancedWpsRequested)
        service.openwrtSnapshotChanged.connect(self.apply_snapshot)
        self.apply_snapshot(service.openwrt_snapshot)

    def _selection_changed(self, bssids):
        """把 AP 选择交给常驻服务，多个功能共用同一集合。"""

        self.service.set_openwrt_selected_bssids(bssids)

    def apply_snapshot(self, snapshot):
        """从常驻快照刷新表格、进度和动作状态。"""

        self.access_points.set_access_points(snapshot.access_points)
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
        )

    def show_advanced_wps(self):
        """在主线程显示高级 Pin 参数弹窗，不启动远程任务。"""

        defaults = self.settings.get("wps_defaults", {}) if isinstance(self.settings, dict) else {}
        dialog = AdvancedWpsDialog(defaults, self)
        if dialog.exec():
            self.actionRequested.emit("advanced_wps_confirmed")


class OpenWrtPage(QWidget):
    """OpenWrt 远程抓包页面，内部严格保留两个顶层标签。

    参数：service 是 ResidentRuntime 持有的常驻服务；settings 是标准化配置。
    返回值：无。副作用：创建页面控件并订阅服务快照，不执行远程命令。
    """

    actionRequested = Signal(str)
    settingsChanged = Signal()

    def __init__(self, service, settings, info_panel=None, settings_info_panel=None, parent=None):
        super().__init__(parent)
        self.service = service
        self.setObjectName("openwrtCapturePage")
        self.settings = settings
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("openwrtCaptureTabs")
        self.capture_page = OpenWrtCapturePage(service, settings, info_panel, self.tabs)
        self.settings_page = CaptureSettingsPage(
            service,
            settings,
            settings_info_panel,
            self.tabs,
        )
        self.tabs.addTab(self.capture_page, "常规抓包")
        self.tabs.addTab(self.settings_page, "抓包设置")
        self.tabs.setCurrentIndex(1 if settings.get("last_tab") == "settings" else 0)
        # 打开目录放在标签栏同一行右上角，两个内部标签下都可见。
        self.open_dir_button = create_page_text_button(self.tabs, "打开目录", "打开抓包结果保存目录。")
        self.open_dir_button.setFixedHeight(26)
        self.open_dir_button.clicked.connect(lambda: self.actionRequested.emit("open_output_dir"))
        self.tabs.setCornerWidget(self.open_dir_button, Qt.TopRightCorner)
        root.addWidget(self.tabs)
        self.capture_page.actionRequested.connect(self.actionRequested)
        self.capture_page.columnWidthsChanged.connect(self._column_widths_changed)
        self.capture_page.advancedWpsRequested.connect(self.capture_page.show_advanced_wps)
        self.settings_page.actionRequested.connect(self.actionRequested)
        self.settings_page.settingsChanged.connect(self.settingsChanged)
        self.tabs.currentChanged.connect(self._tab_changed)

    def _tab_changed(self, index):
        """保存两个内部标签的最后位置；任务切换确认由后端接入阶段处理。"""

        self.settings["last_tab"] = "settings" if index == 1 else "capture"
        self.settingsChanged.emit()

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
        data.update(self.capture_page.tools.collect_settings())
        return data

    def set_light_theme(self, enabled):
        """由父页面统一切换主题；具体颜色由页面 QSS 负责。"""

        return None

    def connection_settings(self):
        """返回页面当前 SSH 和普通配置，明确不包含密码。"""

        return self.collect_settings()

    def apply_scale(self):
        """由父页面统一触发 Qt 布局重算。"""

        self.updateGeometry()

    def has_background_activity(self):
        """返回服务是否有正在执行的抓包任务。"""

        return self.service.is_busy

    def dispose(self):
        """页面释放前断开服务快照信号。"""

        try:
            self.service.openwrtSnapshotChanged.disconnect(self.capture_page.apply_snapshot)
            self.service.openwrtSnapshotChanged.disconnect(self.settings_page._apply_snapshot)
        except (RuntimeError, TypeError):
            pass
