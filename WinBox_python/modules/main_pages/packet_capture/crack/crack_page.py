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
    clearFinished = Signal(str)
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
        self.work_page.targets._preset_names = {p["id"]: p["name"] for p in settings.get("dictionary_presets", ()) or ()}
        self.work_page._rendered_targets = None
        self.work_page.apply_snapshot(service.snapshot)
        self.work_page.tools.load_settings(settings)
        self.work_page.restore_splitter_sizes(settings.get("info_splitter_sizes"))
        self.work_page.targets.set_masked(
            settings.get("mask_bssid_column", False), settings.get("mask_ssid_column", False))
        self.work_page.targets.maskingChanged.connect(self.settingsChanged)
        self.work_page.targets.checkedChanged.connect(lambda *_: self.settingsChanged.emit())
        self.settings_page = CrackSettingsPage(service, settings, settings_info_panel, self.tabs)
        self.work_page.targets.filesDropped.connect(self._import_dropped_files)
        self.work_page.targets.groupAction.connect(self._group_action)
        self.work_page.targets.selectionGroupRequested.connect(
            lambda identities: self._group_action("from_selection", "", identities))
        self.work_page.targets.groupDeleteRequested.connect(self._delete_groups)
        self.work_page.targets.clearHistoryRequested.connect(self._clear_history)
        service.importPrepared.connect(self._import_prepared)
        service.importDirectoriesChanged.connect(self._import_directories)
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
        from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog
        from modules.crack_services.capture_import_warning import CaptureImportWarning
        entries, _groups, suggestions, _notes, diagnostics, _settings = prepared
        uncertain = [path for path, _group in entries if isinstance(diagnostics.get(path), CaptureImportWarning)]
        approved = ()
        if uncertain:
            message = "以下文件有握手数据，但未找到通过严格校验的组合，可能跑不出有效密码。\n\n"
            message += "\n\n".join(f"{path}\n{diagnostics[path]}" for path in uncertain)
            dialog = ConfirmDialog("是否仍要导入", message, self, yes_text="仍要导入", no_text="跳过这些文件")
            if dialog.exec() == dialog.Accepted:
                approved = tuple(uncertain)
        rejected = [path for path, _group in entries if is_capture_file(path) and suggestions.get(path) is None]
        if rejected:
            MessageDialog("部分文件无法导入", "以下文件未能生成有效输入；缺少必要数据或无法解析时，强制导入也不能运行。\n\n"
                          + "\n\n".join(f"{path}\n{diagnostics.get(path, '无法解析。')}" for path in rejected), self).exec()
        missing = [path for path, _group in entries
                   if is_capture_file(path) and suggestions.get(path) == ""
                   and (path not in uncertain or path in approved)]
        values, accepted = {}, True
        if missing:
            dialog = SsidConfirmDialog(missing, self, diagnostics={p: str(reason) for p, reason in diagnostics.items()})
            accepted = dialog.exec() == dialog.Accepted
            if accepted:
                values = dialog.ssid_map()
        self.service.finish_import_preparation(prepared, values, accepted, unverified_paths=approved)

    def _import_directories(self, directories):
        """成功提交后保存文件和文件夹各自的位置；取消不触发。"""
        self.settings.update(directories)
        self.settingsChanged.emit()

    def _group_action(self, action, group_id, target_ids=()):
        """分组菜单使用统一主题弹窗；删除仅移除名单引用。"""
        from modules.common_widgets.common_dialogs import ConfirmDialog
        from .group_dialog import GroupNameDialog
        group = next((g for g in self.service.snapshot.groups if g.group_id == group_id), None)
        if action == "delete":
            self._delete_groups((group_id,), ())
            return
        if self.service.is_busy:
            return
        if action == "start":
            self.service.start_group_async(group_id, self.collect_settings())
        elif action in {"add", "rename", "from_selection"}:
            target_ids = tuple(dict.fromkeys(target_ids))
            if action == "from_selection" and not target_ids:
                return
            dialog = GroupNameDialog(group.name if action == "rename" and group else "新建分组", self)
            if dialog.exec() == dialog.Accepted and dialog.edit.text().strip():
                if action == "add":
                    self.service.add_group(dialog.edit.text())
                elif action == "from_selection":
                    self.service.create_group_from_selection(target_ids, dialog.edit.text())
                elif group:
                    self.service.rename_group(group_id, dialog.edit.text())

    def _delete_groups(self, group_ids, target_ids=()):
        """一次确认并删除冻结的分组与信号范围，后台清理不阻塞下一次删除。"""
        from modules.common_widgets.common_dialogs import ConfirmDialog
        if self.service.is_busy and not self.service.target_cleanup_only:
            self.service.messageGenerated.emit("当前任务尚未结束，请停止后再删除分组。", "warning")
            return
        groups = tuple(g.group_id for g in self.service.snapshot.groups if g.group_id in group_ids)
        wanted = tuple(t.target_id for t in self.service.snapshot.targets
                       if t.group_id in groups or t.target_id in target_ids)
        if not groups and not wanted:
            return
        dialog = ConfirmDialog("删除分组", f"删除 {len(groups)} 个分组及 {len(wanted)} 个信号？\n"
            "原始包和结果文件保留；独占工作副本及检查点会在后台清理。", self)
        if dialog.exec() == dialog.Accepted:
            if not self.service.delete_groups(groups, wanted):
                self.service.messageGenerated.emit("分组删除未执行：任务状态已变化，请等当前导入或运行结束后再删除。", "warning")

    def _clear_history(self, identities):
        """确认冻结的目标范围后清除完成历史，不删除密码或来源文件。"""
        from modules.common_widgets.common_dialogs import ConfirmDialog
        if self.service.is_busy:
            return
        wanted = tuple(t.target_id for t in self.service.snapshot.targets if t.target_id in identities)
        if wanted and ConfirmDialog("清除已跑预设记录",
                f"清除选中 {len(wanted)} 个信号的预设与字典完成记录？\n下次运行将重新计算，密码和文件保留。",
                self).exec() == ConfirmDialog.Accepted:
            self.service.clear_preset_history(wanted)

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
        self.work_page.targets._preset_names = {p["id"]: p["name"] for p in data["dictionary_presets"]}
        from PySide6.QtCore import QSignalBlocker
        with QSignalBlocker(self.work_page.targets):
            for target in self.work_page.targets._targets:
                text = "、".join(self.work_page.targets._preset_names.get(identity, identity)
                                for identity in target.completed_preset_ids) or "—"
                item = self.work_page.targets._items[target.target_id]
                item.setText(6, text)
                item.setToolTip(6, text)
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
                             (self.service.importDirectoriesChanged, self._import_directories),
                             (self.service.devicesChanged, self.settings_page._apply_devices),
                             (self.service.snapshotChanged, self.settings_page._apply_busy_state)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass


__all__ = ["CrackPage"]
