"""跑包标签容器：工作、设置、字典设置和独立文件工具。"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from .crack_settings_page import CrackSettingsPage
from .dictionary_settings_page import DictionarySettingsPage
from .crack_work_page import CrackWorkPage
from .wordlist_tools_page import WordlistToolsPage
from .conversion_page import ConversionPage


class CrackPage(QWidget):
    """跑包内部标签容器，以稳定配置键保存标签位置。

    参数 service 是常驻跑包服务；settings 是标准化 crack 配置；info_panel
    是跑包信息窗，settings_info_panel 是设置页右侧信息窗。页面只装配控件与
    转发信号，不启动 hashcat。
    """

    actionRequested = Signal(str)
    settingsChanged = Signal()
    navigationChanged = Signal(str)
    deleteTargets = Signal(object)
    retryTargets = Signal(object)
    clearFinished = Signal()
    exportTargets = Signal(object)

    def __init__(self, service, settings, info_panel=None, parent=None,
                 settings_info_panel=None, tools_info_panel=None, conversion_info_panel=None):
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
        self.work_page.targets.filesDropped.connect(self._import_dropped_files)
        self.work_page.targets.groupAction.connect(self._group_action)
        service.importPrepared.connect(self._import_prepared)
        self.tabs.addTab(self.work_page, "跑包")
        self.tabs.addTab(self.settings_page, "设置")
        self.dictionary_page = DictionarySettingsPage(service, settings, self.tabs)
        self.tabs.addTab(self.dictionary_page, "字典设置")
        service.wordlist_tools.initialize(settings.get("wordlist_tools", {}))
        self.tools_page = WordlistToolsPage(service, self.tabs, tools_info_panel)
        self.tabs.addTab(self.tools_page, "字典去重")
        service.handshake_conversion.initialize(settings.get("handshake_conversion", {}))
        self.conversion_page = ConversionPage(service, self.tabs, conversion_info_panel)
        self.tabs.addTab(self.conversion_page, "握手包格式转换")
        index = {"work": 0, "settings": 1, "dictionary": 2, "tools": 3, "conversion": 4}.get(settings.get("last_tab"), 0)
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
        self.dictionary_page.settingsChanged.connect(self.settingsChanged)
        self.settings_page.actionRequested.connect(self.actionRequested)
        self.tabs.currentChanged.connect(self._tab_changed)

    def _import_dropped_files(self, paths):
        """拖入目标复用后台导入入口及当前设置。"""
        self.service.prepare_import_async(paths, self.collect_settings())

    def _import_prepared(self, prepared):
        """所有导入入口共用后台识别结果，主线程只确认缺失名称。"""
        from modules.crack_services.hash_import import is_capture_file
        from .ssid_dialog import SsidConfirmDialog
        entries, _groups, suggestions, _notes, diagnostics, _settings = prepared
        missing = [path for path, _group in entries
                   if is_capture_file(path) and suggestions.get(path) == ""]
        values, accepted = {}, True
        if missing:
            dialog = SsidConfirmDialog(missing, self, diagnostics=diagnostics)
            accepted = dialog.exec() == dialog.Accepted
            if accepted:
                values = dialog.ssid_map()
        self.service.finish_import_preparation(prepared, values, accepted)

    def _group_action(self, action, group_id):
        """分组菜单使用统一主题弹窗；删除仅移除名单引用。"""
        from modules.common_widgets.common_dialogs import ConfirmDialog
        from .group_dialog import GroupNameDialog
        group = next((g for g in self.service.snapshot.groups if g.group_id == group_id), None)
        if self.service.is_busy:
            return
        if action == "start":
            self.service.start_group_async(group_id, self.collect_settings())
        elif action == "delete" and group:
            count = sum(t.group_id == group_id for t in self.service.snapshot.targets)
            if ConfirmDialog("删除分组", f"删除 {group.name} 及其 {count} 个目标？\n原始包、结果及检查点文件均保留。",
                             self).exec() == ConfirmDialog.Accepted:
                self.service.delete_group(group_id)
        elif action in {"add", "rename"}:
            dialog = GroupNameDialog(group.name if action == "rename" and group else "新建分组", self)
            if dialog.exec() == dialog.Accepted:
                if action == "add":
                    self.service.add_group(dialog.edit.text())
                elif group:
                    self.service.rename_group(group_id, dialog.edit.text())

    def _tab_changed(self, index):
        """保存内部标签的最后位置，不触发后台动作。"""

        self.settings["last_tab"] = ("work", "settings", "dictionary", "tools", "conversion")[index]
        self.navigationChanged.emit(self.settings["last_tab"])

    def collect_settings(self):
        """收集跑包普通设置；字典顺序即列表顺序，跑完动作来自工具栏。"""

        data = dict(self.settings)
        data.update(self.settings_page.collect_settings())
        data.update(self.dictionary_page.collect_settings())
        self.work_page.tools.sync_presets(data["dictionary_presets"])
        data.update(self.work_page.tools.collect_settings())
        data.update(self.work_page.targets.mask_state())
        data["targets"] = self.service.saved_targets_snapshot()
        data["info_splitter_sizes"] = self.work_page.splitter_sizes()
        data["wordlist_tools"] = self.service.wordlist_tools.preferences
        data["handshake_conversion"] = self.service.handshake_conversion.preferences
        return data

    def dispose(self):
        """页面释放前断开服务快照信号；hashcat 会话归常驻服务，不停止。"""

        self.work_page._secrets.clear()
        self.tools_page.dispose()
        self.dictionary_page.dispose()
        self.conversion_page.dispose()
        for signal, slot in ((self.service.snapshotChanged, self.work_page.apply_snapshot),
                             (self.service.importPrepared, self._import_prepared),
                             (self.service.devicesChanged, self.settings_page._apply_devices),
                             (self.service.snapshotChanged, self.settings_page._apply_busy_state)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass


__all__ = ["CrackPage"]
