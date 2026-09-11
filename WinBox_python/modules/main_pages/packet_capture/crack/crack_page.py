"""跑包双标签容器：跑包与设置。"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from .crack_settings_page import CrackSettingsPage
from .crack_work_page import CrackWorkPage


class CrackPage(QWidget):
    """跑包两个内部标签的容器，结构对标 OpenWrtPage。

    参数 service 是常驻跑包服务；settings 是标准化 crack 配置；info_panel
    是跑包信息窗，settings_info_panel 是设置页右侧信息窗。页面只装配控件与
    转发信号，不启动 hashcat。
    """

    actionRequested = Signal(str)
    settingsChanged = Signal()
    deleteTargets = Signal(object)
    retryTargets = Signal(object)
    clearFinished = Signal()
    exportTargets = Signal(object)

    def __init__(self, service, settings, info_panel=None, parent=None,
                 settings_info_panel=None):
        super().__init__(parent)
        self.service = service
        self.setObjectName("crackPage")
        self.settings = settings
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName("crackCaptureTabs")
        self.work_page = CrackWorkPage(service, info_panel, self.tabs)
        self.work_page.tools.load_settings(settings)
        self.work_page.restore_splitter_sizes(settings.get("info_splitter_sizes"))
        self.work_page.targets.set_masked(
            settings.get("mask_bssid_column", False), settings.get("mask_ssid_column", False))
        self.work_page.targets.maskingChanged.connect(self.settingsChanged)
        self.work_page.targets.checkedChanged.connect(lambda *_: self.settingsChanged.emit())
        self.settings_page = CrackSettingsPage(service, settings, settings_info_panel, self.tabs)
        self.tabs.addTab(self.work_page, "跑包")
        self.tabs.addTab(self.settings_page, "设置")
        index = 1 if isinstance(settings, dict) and settings.get("last_tab") == "settings" else 0
        self.tabs.setCurrentIndex(index)
        root.addWidget(self.tabs)
        self.work_page.actionRequested.connect(self.actionRequested)
        self.work_page.deleteTargets.connect(self.deleteTargets)
        self.work_page.retryTargets.connect(self.retryTargets)
        self.work_page.clearFinished.connect(self.clearFinished)
        self.work_page.exportTargets.connect(self.exportTargets)
        self.work_page.splitterChanged.connect(self.settingsChanged)
        self.work_page.tools.settingsChanged.connect(self.settingsChanged)
        self.settings_page.settingsChanged.connect(self.settingsChanged)
        self.settings_page.actionRequested.connect(self.actionRequested)
        self.tabs.currentChanged.connect(self._tab_changed)

    def _tab_changed(self, index):
        """保存两个内部标签的最后位置，不触发跑包动作。"""

        self.settings["last_tab"] = "settings" if index == 1 else "work"
        self.settingsChanged.emit()

    def collect_settings(self):
        """收集跑包普通设置；字典顺序即列表顺序，跑完动作来自工具栏。"""

        data = dict(self.settings)
        data.update(self.settings_page.collect_settings())
        data.update(self.work_page.tools.collect_settings())
        data.update(self.work_page.targets.mask_state())
        data["targets"] = self.service.saved_targets_snapshot()
        data["info_splitter_sizes"] = self.work_page.splitter_sizes()
        return data

    def dispose(self):
        """页面释放前断开服务快照信号；hashcat 会话归常驻服务，不停止。"""

        self.work_page._tick_timer.stop()
        self.work_page._secrets.clear()
        for signal, slot in ((self.service.snapshotChanged, self.work_page.apply_snapshot),
                             (self.service.devicesChanged, self.settings_page._apply_devices),
                             (self.service.snapshotChanged, self.settings_page._apply_busy_state)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass


__all__ = ["CrackPage"]
