"""跑包标签容器：工作、设置、字典设置和独立文件工具。"""

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from .crack_work_page import CrackWorkPage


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
    TAB_KEYS = ("work", "settings", "dictionary", "tools", "conversion")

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
        self.work_page.targets.filesDropped.connect(self._import_dropped_files)
        self.work_page.targets.groupAction.connect(self._group_action)
        self.work_page.targets.selectionGroupRequested.connect(
            lambda identities: self._group_action("from_selection", "", identities))
        self.work_page.targets.groupDeleteRequested.connect(self._delete_groups)
        self.work_page.targets.clearHistoryRequested.connect(self._clear_history)
        service.importPrepared.connect(self._import_prepared)
        service.importDirectoriesChanged.connect(self._import_directories)
        self.tabs.addTab(self.work_page, "跑包")
        self._pages = {"work": self.work_page}
        self._info_panels = {"settings": settings_info_panel, "tools": tools_info_panel,
                             "conversion": conversion_info_panel}
        for panel in self._info_panels.values():
            if panel is not None:
                panel.hide()
        for label in ("设置", "字典设置", "字典去重", "握手包格式转换"):
            self.tabs.addTab(QWidget(self.tabs), label)
        service.wordlist_tools.initialize(settings.get("wordlist_tools", {}))
        service.handshake_conversion.initialize(settings.get("handshake_conversion", {}))
        index = {"work": 0, "settings": 1, "dictionary": 2, "tools": 3, "conversion": 4}.get(settings.get("last_tab"), 0)
        self._load_page(self.TAB_KEYS[index])
        self.tabs.setCurrentIndex(index)
        root.addWidget(self.tabs)
        self.work_page.actionRequested.connect(self.actionRequested)
        self.work_page.deleteTargets.connect(self.deleteTargets)
        self.work_page.retryTargets.connect(self.retryTargets)
        self.work_page.clearFinished.connect(self.clearFinished)
        self.work_page.exportTargets.connect(self.exportTargets)
        self.work_page.splitterChanged.connect(self.settingsChanged)
        self.work_page.tools.settingsChanged.connect(self.settingsChanged)
        self.tabs.currentChanged.connect(self._tab_changed)

    def _load_page(self, key):
        """首次访问才在主线程创建子页，未打开的页面不读字典、不订阅服务。"""
        if key in self._pages:
            return self._pages[key]
        if key == "settings":
            from .crack_settings_page import CrackSettingsPage
            page = CrackSettingsPage(self.service, self.settings, self._info_panels[key], self.tabs)
            page.settingsChanged.connect(self.settingsChanged)
            page.actionRequested.connect(self.actionRequested)
        elif key == "dictionary":
            from .dictionary_settings_page import DictionarySettingsPage
            page = DictionarySettingsPage(self.service, self.settings, self.tabs)
            page.settingsChanged.connect(self.settingsChanged)
        elif key == "tools":
            from .wordlist_tools_page import WordlistToolsPage
            page = WordlistToolsPage(self.service, self.tabs, self._info_panels[key])
        elif key == "conversion":
            from .conversion_page import ConversionPage
            page = ConversionPage(self.service, self.tabs, self._info_panels[key])
            page.refresh_layout_metrics()
        else:
            raise ValueError(f"Unknown crack page: {key}")
        panel = self._info_panels.get(key)
        if panel is not None:
            panel.show()
        index = self.TAB_KEYS.index(key)
        placeholder = self.tabs.widget(index)
        current = self.tabs.currentIndex()
        label = self.tabs.tabText(index)
        self._pages[key] = page
        with QSignalBlocker(self.tabs):
            self.tabs.removeTab(index)
            self.tabs.insertTab(index, page, label)
            self.tabs.setCurrentIndex(current)
        placeholder.deleteLater()
        return page

    @property
    def settings_page(self):
        return self._load_page("settings")

    @property
    def dictionary_page(self):
        return self._load_page("dictionary")

    @property
    def tools_page(self):
        return self._load_page("tools")

    @property
    def conversion_page(self):
        return self._load_page("conversion")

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
        elif action == "export_passwords":
            self.service.export_group_passwords_async(group_id, self.collect_settings())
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

        if not 0 <= index < len(self.TAB_KEYS):
            return
        self._load_page(self.TAB_KEYS[index])
        self.settings["last_tab"] = self.TAB_KEYS[index]
        self.navigationChanged.emit(self.settings["last_tab"])

    def collect_settings(self):
        """收集跑包普通设置；字典顺序即列表顺序，跑完动作来自工具栏。"""

        data = dict(self.settings)
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        data.update(CaptureSettingsManager.normalize_dictionary_presets(data))
        for key in ("settings", "dictionary"):
            if key in self._pages:
                data.update(self._pages[key].collect_settings())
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
        for key in ("tools", "dictionary", "conversion"):
            if key in self._pages:
                self._pages[key].dispose()
        subscriptions = [(self.service.snapshotChanged, self.work_page.apply_snapshot),
                             (self.service.importPrepared, self._import_prepared),
                             (self.service.importDirectoriesChanged, self._import_directories)]
        if "settings" in self._pages:
            page = self._pages["settings"]
            subscriptions.extend(((self.service.devicesChanged, page._apply_devices),
                                  (self.service.snapshotChanged, page._apply_busy_state)))
        for signal, slot in subscriptions:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass


__all__ = ["CrackPage"]
