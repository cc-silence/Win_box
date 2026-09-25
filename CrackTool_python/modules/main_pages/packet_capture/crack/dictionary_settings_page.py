"""字典设置页：来源顺序、元数据导入事务与自定义掩码。"""

from pathlib import Path
from copy import deepcopy
from uuid import uuid4
from threading import Event

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from modules.common_widgets.bounce_scroll_area import BounceScrollArea
from modules.common_widgets.checkbox_paint import CheckboxPaintController
from modules.common_widgets.common_dialogs import MessageDialog
from modules.config_manager import make_portable_path
from modules.main_pages.page_action_buttons import create_page_text_button
from modules.main_pages.packet_capture.ui_helpers import create_capture_card, create_form_row
from .crack_settings_page import DictionaryTableWidget
from modules.common_widgets.resizable_list_panel import ResizableListPanel
from .dictionary_import_dialog import DictionaryDuplicateDialog, DictionaryDuplicateReportDialog, DictionaryHashProgressDialog, DictionaryImportWorker, DictionaryResourcePicker
from .dictionary_preset_widgets import DictionaryPresetTabs, PresetNameDialog


class DictionarySettingsPage(QWidget):
    """只维护字典与掩码；后台仅准备元数据，主线程一次确认后提交。"""

    settingsChanged = Signal()
    importFinished = Signal()

    def __init__(self, service, settings, parent=None):
        super().__init__(parent)
        self.service = service
        self.resource_picker = DictionaryResourcePicker(self)
        self._import_worker = None
        self._cancel = None
        self._dialog = None
        self._preflight_dialog = None
        self._hash_dialog = None
        self._disposed = False
        self._presets = []
        self._editing_id = None
        self._size_descending_next = False
        self._editable_state = None
        self.setObjectName("crackDictionarySettingsPage")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll_area = BounceScrollArea(self)
        self.scroll_area.setObjectName("captureScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(BounceScrollArea.NoFrame)
        content = QWidget(self.scroll_area)
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        self.scroll_area.setWidget(content)
        outer.addWidget(self.scroll_area)
        card, layout = create_capture_card(content, "密码字典",
            "支持从资源管理器直接拖拽导入，支持文本字典和文件夹。点击加号创建预设，可以在跑包页面选择不同预设。跑包时会挨个预设进行跑包，所有勾选的信号跑完一个预设再跑下一个预设。")
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        option_row = QHBoxLayout()
        option_row.setContentsMargins(0, 0, 0, 0)
        option_row.setSpacing(12)
        self.try_ssid_password = QCheckBox("同时把信号名称当密码进行跑包", card)
        self.try_ssid_password.setToolTip("建议保持勾选：先试一次 Wi-Fi 名称是否就是密码，不成功再继续跑字典。名称不符合密码要求或无法读取时自动跳过；关闭则省略这一步。")
        self.try_ssid_password.toggled.connect(self._item_changed)
        self.preset_sequential = QCheckBox("按预设逐轮跑包", card)
        self.preset_sequential.setToolTip("建议保持勾选：多个信号时，先用第一个预设跑完所有信号，再自动用第二个预设跑，以此类推。关闭后每个信号一次跑完所有预设再换下一个信号。")
        self.preset_sequential.toggled.connect(self._item_changed)
        option_row.addWidget(self.try_ssid_password)
        option_row.addWidget(self.preset_sequential)
        option_row.addStretch(1)
        layout.addLayout(option_row)
        self.preset_tabs = DictionaryPresetTabs(card)
        layout.addWidget(self.preset_tabs)
        self.preset_tabs.addRequested.connect(self._add_preset)
        self.preset_tabs.renameRequested.connect(self._rename_preset)
        self.preset_tabs.deleteRequested.connect(self.delete_preset)
        self.preset_tabs.bar.currentChanged.connect(self._switch_preset)
        self.dict_list = DictionaryTableWidget(card, self._append_dictionaries, can_edit=self._can_edit)
        self.dict_list.setObjectName("crackDictionaryList")
        self.dict_list.model().rowsInserted.connect(self._invalidate_editable_state)
        self.dict_list.model().modelReset.connect(self._invalidate_editable_state)
        from .dictionary_health_view import DictionaryHealthDelegate
        self.dict_list.setItemDelegate(DictionaryHealthDelegate(self.dict_list))
        self.dict_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.dict_list.setToolTip("可拖入文本字典或文件夹。勾选要使用的字典，拖动行调整先后顺序；按 Delete 只从列表移除，不删除原文件。")
        self.dict_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.dict_list.customContextMenuRequested.connect(self._open_dict_menu)
        self.dictionary_panel = ResizableListPanel(self.dict_list, card)
        self.dictionary_resize_handle = self.dictionary_panel.handle
        self.dictionary_panel.heightChanged.connect(lambda _height: self.settingsChanged.emit())
        layout.addWidget(self.dictionary_panel)
        self.checkbox_paint = CheckboxPaintController(self.dict_list, column=0,
            can_edit=lambda _index: self._can_edit(), on_finished=self._item_changed)
        row = QHBoxLayout()
        self.dict_add_button = create_page_text_button(card, "添加文件", "选择一个或多个文本字典，每行一个密码。压缩文件请先解压；添加不会修改原文件。")
        self.dict_folder_button = create_page_text_button(card, "添加文件夹", "一次添加文件夹及其子文件夹中的文本字典，适合字典较多时使用。疑似重复的文件会让你选择是否保留。")
        self.dict_remove_button = create_page_text_button(card, "移除选中", "从当前预设移除选中的字典，不删除原文件。")
        self.size_sort_button = create_page_text_button(card, "按大小排序", "按文件从小到大排列；再点一次从大到小。文件夹固定在最上面。排序后跑包按最终顺序执行，拖动调整也一样。")
        self.cancel_button = create_page_text_button(card, "取消导入", "取消本次准备，已有列表保持不变。")
        for button in (self.dict_add_button, self.dict_folder_button, self.dict_remove_button, self.size_sort_button, self.cancel_button):
            row.addWidget(button)
        row.addStretch(1)
        self._dictionary_button_card = card
        for button in (self.dict_add_button, self.dict_folder_button, self.dict_remove_button, self.size_sort_button):
            button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        card.installEventFilter(self)
        layout.addLayout(row)
        root.addWidget(card)
        self._build_mask_card(content, root)
        root.addStretch(1)
        self.dict_list.itemChanged.connect(self._item_changed)
        self.dict_list.orderChanged.connect(self._item_changed)
        self.dict_list.deleteRequested.connect(self._remove_dictionaries)
        self.dict_add_button.clicked.connect(self._add_dictionaries)
        self.dict_folder_button.clicked.connect(self._add_dictionary_folder)
        self.dict_remove_button.clicked.connect(self._remove_dictionaries)
        self.size_sort_button.clicked.connect(self._sort_by_size)
        self.cancel_button.clicked.connect(self._cancel_import)
        self.load_settings(settings)
        service.snapshotChanged.connect(self._apply_busy_state)
        service.dictionary_availability.changed.connect(self._apply_health)
        service.dictionary_availability.confirmationRequested.connect(self._confirm_preflight)
        self._apply_busy_state(service.snapshot)
        self._apply_health()
        if service.dictionary_availability.pending is not None:
            self._confirm_preflight(service.dictionary_availability.pending)

    def eventFilter(self, watched, event):
        """布局重算时按公共按钮实际字体和 QSS 统一三按钮宽度，不随页面拉伸。"""
        if watched is self._dictionary_button_card and event.type() == QEvent.LayoutRequest:
            buttons = (self.dict_add_button, self.dict_folder_button, self.dict_remove_button, self.size_sort_button)
            width = max(button.sizeHint().width() for button in buttons)
            for button in buttons:
                if button.minimumWidth() != width or button.maximumWidth() != width:
                    button.setFixedWidth(width)
        return super().eventFilter(watched, event)

    def _sort_by_size(self):
        """按文件大小切换升序/降序；跑包顺序即列表最终顺序，拖动调整同样生效。"""
        if not self._can_edit():
            return
        self.dict_list.sort_by_size(self._size_descending_next)
        self._size_descending_next = not self._size_descending_next

    def _apply_health(self):
        """服务报告标红叠加本地缺失检查；缺失只标红，不阻止新导入或页面操作。"""
        from pathlib import Path
        from modules.crack_services.dictionary_availability import path_key
        from modules.crack_services.dictionary_sources import TEXT_SUFFIXES
        blocker = QSignalBlocker(self.dict_list)
        for row in range(self.dict_list.topLevelItemCount()):
            item = self.dict_list.topLevelItem(row)
            path = item.data(0, Qt.UserRole)
            reason = self.service.dictionary_availability.health.get(path_key(path), "")
            if not reason:
                try:
                    shown = Path(str(path))
                    if shown.suffix.lower() in TEXT_SUFFIXES and not shown.exists():
                        reason = f"文件不存在或已移动：{path}。请恢复原文件，或移除该条目后重新添加。"
                except (OSError, ValueError):
                    pass
            for column in range(3):
                item.setData(column, Qt.UserRole + 4, bool(reason))
                item.setToolTip(column, reason or path)
        del blocker
        self.dict_list.viewport().update()

    def _confirm_preflight(self, pending):
        """非阻塞主题确认；关闭、取消、退出均不会启动已有等待队列。"""
        from modules.common_widgets.common_dialogs import ConfirmDialog
        if self._disposed or self._preflight_dialog is not None:
            return
        _worker, report = pending
        dialog = ConfirmDialog("部分字典不可读取", "以下来源将被跳过：\n" +
            "\n".join(report["failures"].values()) + "\n是否继续执行可用项（包括已启用的信号名称尝试）？", self,
            yes_text="继续可用项", no_text="取消")
        self._preflight_dialog = dialog

        def finished(result):
            self._preflight_dialog = None
            self.service.dictionary_availability.decide(pending, result == dialog.Accepted)
            dialog.deleteLater()

        dialog.finished.connect(finished)
        dialog.open()

    def _can_edit(self):
        return (not self._disposed and self._cancel is None and
                self.service.snapshot.task_state not in {"starting", "running", "paused", "stopping"})

    def _item_changed(self, *_args):
        if self._can_edit() and not self.checkbox_paint.active:
            self.settingsChanged.emit()

    def _invalidate_editable_state(self, *_args):
        """列表重建或新增条目后，下次状态回放需要重新应用编辑权限。"""
        self._editable_state = None

    def _apply_busy_state(self, snapshot):
        if snapshot.task_state == "stopping" and self._preflight_dialog is not None:
            self._preflight_dialog.reject()
        busy = snapshot.task_state in {"starting", "running", "paused", "stopping"}
        if busy:
            self._cancel_import()
            self.checkbox_paint.cancel()
        editable = self._can_edit()
        self.cancel_button.setVisible(self._cancel is not None)
        self.cancel_button.setEnabled(self._cancel is not None and not self._cancel.is_set())
        if self._editable_state == editable:
            return
        for widget in (self.dict_add_button, self.dict_folder_button,
                       self.dict_remove_button, self.size_sort_button, self.mask_edit, self.preset_tabs,
                       self.try_ssid_password, self.preset_sequential):
            widget.setEnabled(editable)
        self.dict_list.setDragEnabled(editable)
        self.dict_list.setAcceptDrops(editable)
        self.dict_list.setEditTriggers(QAbstractItemView.NoEditTriggers)
        blocker = QSignalBlocker(self.dict_list)
        for row in range(self.dict_list.topLevelItemCount()):
            item = self.dict_list.topLevelItem(row)
            flags = item.flags() & ~(Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled | Qt.ItemIsEditable)
            if editable:
                flags |= Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled
            item.setFlags(flags)
        del blocker
        self._editable_state = editable

    def _cancel_import(self):
        if self._cancel is not None:
            self._cancel.set()
            self.cancel_button.setEnabled(False)
        if self._dialog is not None:
            self._dialog.reject()

    def dispose(self):
        """断开页面订阅并取消本页导入；后台信号对象由应用持有直至结束。"""
        if self._disposed:
            return
        self._disposed = True
        if self._preflight_dialog is not None:
            self._preflight_dialog.reject()
        self.service.dictionary_availability.changed.disconnect(self._apply_health)
        self.service.dictionary_availability.confirmationRequested.disconnect(self._confirm_preflight)
        self._cancel_import()
        self.service.snapshotChanged.disconnect(self._apply_busy_state)
        if self._import_worker is not None:
            self._import_worker.completed.disconnect(self._import_completed)
        self.checkbox_paint.cancel()

    def _dictionary_start_dir(self):
        manager = self.resource_picker.settings_manager
        # 失效目录由选择器处理，避免在 GUI 线程检查可能离线的存储。
        return str(manager.resolve_path(self._dictionary_dir or "{USER_DOWNLOADS}"))

    def _add_dictionaries(self):
        self._choose_sources(False)

    def _add_dictionary_folder(self):
        self._choose_sources(True)

    def _choose_sources(self, directory):
        if not self._can_edit():
            return
        selected = self.resource_picker.choose("添加字典文件夹" if directory else "添加密码字典",
                                               self._dictionary_start_dir(), directory=directory)
        if selected and self._can_edit():
            self._append_dictionaries(selected)

    def _append_dictionaries(self, selected):
        """冻结当前来源后异步枚举；选择框和拖入共用此入口。"""
        if not selected or not self._can_edit():
            return False
        self._cancel = Event()
        self.destroyed.connect(self._cancel.set)
        data = self.collect_settings()
        self._import_origin = self._editing_id
        existing = next(p["dictionaries"] for p in data["dictionary_presets"] if p["id"] == self._editing_id)
        others = [dict(entry, preset_name=p["name"]) for p in data["dictionary_presets"]
                  if p["id"] != self._editing_id for entry in p["dictionaries"]]
        worker = DictionaryImportWorker(existing, selected, self._cancel, others=others,
                                        preset_name=next(p["name"] for p in self._presets if p["id"] == self._editing_id))
        self._import_worker = worker
        worker.completed.connect(self._import_completed)
        worker.hashProgress.connect(self._hash_progress)
        self._apply_busy_state(self.service.snapshot)
        try:
            worker.start()
        except RuntimeError as exc:
            self._import_completed({"error": f"无法启动字典导入：{exc}。请稍后重试。", "token": self._cancel})
            worker.deleteLater()
            return False
        return True

    def _hash_progress(self, current, total, path):
        """首次实际内容核对时提示用户，进度由后台线程以信号交回主线程。"""
        if self._disposed or self._cancel is None:
            return
        if self._hash_dialog is None:
            self._hash_dialog = DictionaryHashProgressDialog(self._cancel, self)
            self._hash_dialog.show()
        self._hash_dialog.update_progress(current, total, path)
    def _import_completed(self, result):
        """模态确认返回后再次核对取消和忙碌状态，确保整个导入原子提交。"""
        from modules.crack_services.dictionary_sources import commit_dictionary_import, duplicate_report
        token = result["token"]
        if token is not self._cancel or self._disposed:
            return
        def allowed():
            return (not self._disposed and not token.is_set() and
                    self._editing_id == self._import_origin and
                    self.service.snapshot.task_state not in {"starting", "running", "paused", "stopping"})
        try:
            if not allowed() or result.get("cancelled"):
                return
            if result.get("error"):
                MessageDialog("无法添加字典", result["error"], self.window()).exec()
                return
            plan = result["plan"]
            accepted = set()
            if plan["suspects"]:
                self._dialog = DictionaryDuplicateDialog(plan["suspects"], allowed, self)
                if self._dialog.exec() != self._dialog.Accepted:
                    return
                accepted = self._dialog.accepted_paths
            if not allowed():
                return
            additions = commit_dictionary_import(plan, accepted)
            duplicates = duplicate_report(plan, accepted)
            before = self.collect_settings()
            blocker = QSignalBlocker(self.dict_list)
            for source in additions:
                existing = next((self.dict_list.topLevelItem(row) for row in range(self.dict_list.topLevelItemCount())
                    if Path(self.dict_list.topLevelItem(row).data(0, Qt.UserRole)) == Path(source["path"])), None)
                if existing is not None:
                    existing.setData(0, Qt.UserRole + 2, source["excluded_paths"])
                else:
                    self.dict_list.add_source(source["path"], source["enabled"], metadata=source,
                                              excluded_paths=source["excluded_paths"])
            del blocker
            if additions:
                first = additions[0]
                self._dictionary_dir = str(Path(first["path"]) if first["folder"] else Path(first["path"]).parent)
            if self.collect_settings() != before:
                self.settingsChanged.emit()
            if duplicates and allowed():
                report_dialog = DictionaryDuplicateReportDialog(duplicates, self)
                report_dialog.exec()
                report_dialog.deleteLater()
            elif not additions and allowed():
                skipped = [str(item.get("path", "")) for item in plan.get("skipped_paths", ())
                           if str(item.get("path", "")).strip()]
                if skipped:
                    shown = "\n".join(skipped[:8])
                    if len(skipped) > 8:
                        shown += f"\n等共 {len(skipped)} 个文件"
                    MessageDialog("已导入过该字典", f"以下字典已在当前预设中，无需重复添加：\n{shown}", self.window()).exec()
        finally:
            if self._hash_dialog is not None:
                self._hash_dialog.hide()
                self._hash_dialog.deleteLater()
                self._hash_dialog = None
            if self._dialog is not None:
                self._dialog.deleteLater()
                self._dialog = None
            self.destroyed.disconnect(token.set)
            self._cancel = None
            self._import_worker = None
            if not self._disposed:
                self._apply_busy_state(self.service.snapshot)
                self.importFinished.emit()

    def _remove_dictionaries(self):
        if not self._can_edit():
            return
        items = self.dict_list.selectedItems()
        for item in items:
            self.dict_list.takeTopLevelItem(self.dict_list.indexOfTopLevelItem(item))
        if items:
            self.settingsChanged.emit()

    def _open_dict_menu(self, position):
        from modules.dialog_theme import create_themed_menu, detect_light_theme
        if not self._can_edit():
            return
        clicked = self.dict_list.itemAt(position)
        if clicked is not None and not clicked.isSelected():
            self.dict_list.clearSelection()
            clicked.setSelected(True)
        selected = self.dict_list.selectedItems()
        menu = create_themed_menu(self, detect_light_theme(self))
        mark = menu.addAction("勾选选中项") if selected else None
        unmark = menu.addAction("取消勾选选中项") if selected else None
        mark_all = menu.addAction("全部勾选")
        unmark_all = menu.addAction("全部取消勾选")
        top = menu.addAction("移动到最上面") if len(selected) == 1 else None
        bottom = menu.addAction("移动到最下面") if len(selected) == 1 else None
        menu.addSeparator()
        delete = menu.addAction(f"删除（{len(selected)}）") if selected else None
        locate = menu.addAction("打开文件所在位置") if len(selected) == 1 else None
        chosen = menu.exec(self.dict_list.viewport().mapToGlobal(position))
        if chosen is None or not self._can_edit():
            return
        if chosen in (mark, unmark, mark_all, unmark_all):
            blocker = QSignalBlocker(self.dict_list)
            items = ([self.dict_list.topLevelItem(row) for row in range(self.dict_list.topLevelItemCount())]
                     if chosen in (mark_all, unmark_all) else selected)
            for item in items:
                item.setCheckState(0, Qt.Checked if chosen in (mark, mark_all) else Qt.Unchecked)
            del blocker
            self.settingsChanged.emit()
        elif chosen == delete:
            self._remove_dictionaries()
        elif chosen == top:
            self._move_dictionary(selected[0], 0)
        elif chosen == bottom:
            self._move_dictionary(selected[0], self.dict_list.topLevelItemCount() - 1)
        elif chosen == locate:
            self._locate_dictionary(selected[0])

    def _move_dictionary(self, item, row):
        if not self._can_edit():
            return
        current = self.dict_list.indexOfTopLevelItem(item)
        if current != row:
            self.dict_list.insertTopLevelItem(row, self.dict_list.takeTopLevelItem(current))
            self.dict_list.setCurrentItem(item)
            self.settingsChanged.emit()

    def _locate_dictionary(self, item):
        from modules.platform_services.windows_shortcuts import select_file_in_explorer
        try:
            select_file_in_explorer(Path(item.data(0, Qt.UserRole)))
        except (OSError, ValueError) as exc:
            MessageDialog("定位字典失败", str(exc), self.window()).exec()

    def load_settings(self, settings):
        """加载来源排除记忆；不保存，不枚举文件夹或读取字典正文。"""
        self._cancel_import()
        self.checkbox_paint.cancel()
        manager = self.resource_picker.settings_manager
        normalized = manager.normalize_dictionary_presets(settings)
        with QSignalBlocker(self.try_ssid_password):
            self.try_ssid_password.setChecked(manager._bool(settings.get("try_ssid_password"), True))
        with QSignalBlocker(self.preset_sequential):
            self.preset_sequential.setChecked(manager._bool(settings.get("preset_sequential"), True))
        self._presets = normalized["dictionary_presets"]
        self._editing_id = normalized["editing_dictionary_preset"]
        bar = self.preset_tabs.bar
        tab_blocker = QSignalBlocker(bar)
        while bar.count():
            bar.removeTab(0)
        for preset in self._presets:
            index = bar.addTab(preset["name"])
            bar.setTabData(index, preset["id"])
        bar.setCurrentIndex(next(i for i, p in enumerate(self._presets) if p["id"] == self._editing_id))
        blocker = QSignalBlocker(self.dict_list)
        self._dictionary_dir = str(settings.get("dictionary_dir", "") or "")
        self.dictionary_panel.set_panel_height(settings.get("dictionary_table_height", 240))
        self.dict_list.clear()
        for entry in next(p["dictionaries"] for p in self._presets if p["id"] == self._editing_id):
            self.dict_list.add_source(manager.resolve_path(entry["path"]), entry["enabled"],
                                     excluded_paths=[str(manager.resolve_path(path)) for path in entry["excluded_paths"]])
        self.mask_edit.setText(str(settings.get("mask", "") or ""))
        del blocker, tab_blocker
        self._apply_busy_state(self.service.snapshot)

    def collect_settings(self):
        """显式高度偏好与完整来源记录一起保存，隐藏页几何不参与。"""
        dictionaries = []
        for row in range(self.dict_list.topLevelItemCount()):
            item = self.dict_list.topLevelItem(row)
            dictionaries.append({"path": make_portable_path(item.data(0, Qt.UserRole)),
                "enabled": item.checkState(0) == Qt.Checked,
                "excluded_paths": [make_portable_path(path) for path in (item.data(0, Qt.UserRole + 2) or [])]})
        for preset in self._presets:
            if preset["id"] == self._editing_id:
                preset["dictionaries"] = dictionaries
        return {"dictionary_presets": deepcopy(self._presets), "editing_dictionary_preset": self._editing_id,
                "try_ssid_password": self.try_ssid_password.isChecked(),
                "preset_sequential": self.preset_sequential.isChecked(),
                "dictionaries": deepcopy(self._presets[0]["dictionaries"]), "mask": self.mask_edit.text().strip(),
                "dictionary_dir": make_portable_path(self._dictionary_dir) if self._dictionary_dir else "",
                "dictionary_table_height": self.dictionary_panel.panel_height}

    def _switch_preset(self, index):
        """先保存旧标签，再加载新标签；导入期间禁止改变所属预设。"""
        if index < 0 or not self._presets:
            return
        identity = self.preset_tabs.bar.tabData(index)
        if identity == self._editing_id:
            return
        if not self._can_edit():
            blocker = QSignalBlocker(self.preset_tabs.bar)
            self.preset_tabs.bar.setCurrentIndex(next(i for i, p in enumerate(self._presets) if p["id"] == self._editing_id))
            return
        self.collect_settings()
        self.checkbox_paint.cancel()
        self._editing_id = identity
        manager = self.resource_picker.settings_manager
        blocker = QSignalBlocker(self.dict_list)
        self.dict_list.clear()
        for entry in next(p["dictionaries"] for p in self._presets if p["id"] == identity):
            self.dict_list.add_source(manager.resolve_path(entry["path"]), entry["enabled"],
                excluded_paths=[str(manager.resolve_path(path)) for path in entry["excluded_paths"]])
        del blocker
        self._apply_health()
        self.settingsChanged.emit()

    def _add_preset(self):
        if not self._can_edit():
            return
        dialog = PresetNameDialog("", self)
        try:
            if dialog.exec() == dialog.Accepted and self._can_edit():
                self.add_preset(dialog.edit.text())
        finally:
            dialog.deleteLater()

    def add_preset(self, name):
        """创建稳定 ID，名称不承担身份；返回新 ID。"""
        if not name.strip() or not self._can_edit():
            return None
        self.collect_settings()
        identity = uuid4().hex
        self._presets.append({"id": identity, "name": name.strip()[:128], "dictionaries": []})
        index = self.preset_tabs.bar.addTab(name.strip()[:128])
        self.preset_tabs.bar.setTabData(index, identity)
        self.preset_tabs.bar.setCurrentIndex(index)
        return identity

    def _rename_preset(self, index):
        if not 0 <= index < len(self._presets) or not self._can_edit():
            return
        identity = self._presets[index]["id"]
        dialog = PresetNameDialog(self._presets[index]["name"], self)
        try:
            if dialog.exec() == dialog.Accepted and self._can_edit():
                self.rename_preset(identity, dialog.edit.text())
        finally:
            dialog.deleteLater()

    def rename_preset(self, identity, name):
        """重命名只改标签，不改变导入归属或运行选择。"""
        if not name.strip() or not self._can_edit():
            return False
        for index, preset in enumerate(self._presets):
            if preset["id"] == identity:
                preset["name"] = name.strip()[:128]
                self.preset_tabs.bar.setTabText(index, preset["name"])
                self.settingsChanged.emit()
                return True
        return False

    def delete_preset(self, identity):
        """仅删除预设配置；当前项切右邻或左邻，最后一项保留来源回默认。"""
        if not self._can_edit():
            return False
        index = next((i for i, p in enumerate(self._presets) if p["id"] == identity), -1)
        if index < 0:
            return False
        data = self.collect_settings()
        if len(self._presets) == 1:
            data["dictionary_presets"] = []
            self.load_settings(data)
        else:
            bar = self.preset_tabs.bar
            # 切换与移除合为一次保存，避免中间配置触发运行选择同步。
            with QSignalBlocker(self):
                if identity == self._editing_id:
                    bar.setCurrentIndex(index + 1 if index + 1 < len(self._presets) else index - 1)
                with QSignalBlocker(bar):
                    self._presets.pop(index)
                    bar.removeTab(index)
            self.preset_tabs._sync_geometry()
        self.settingsChanged.emit()
        return True

    def _build_mask_card(self, parent, root):
        card, layout = create_capture_card(parent, "自定义掩码",
            "字典都跑完还没出结果时，按你写的格式再拼一轮。完全不知道就留空，只跑字典。")
        self.mask_edit = QLineEdit(card)
        self.mask_edit.setObjectName("captureLineEdit")
        self.mask_edit.setPlaceholderText("如 ?d?d?d?d?d?d?d?d（8 位数字），留空只跑字典")
        layout.addLayout(create_form_row(card, "掩码格式", self.mask_edit,
            "知道密码的大致格式时才填写，例如 8 位数字可填 ?d?d?d?d?d?d?d?d；不清楚就留空。字典试完后才尝试这些组合，位数越多耗时越长。仅 GPU 支持，CPU 模式必须留空。"))
        cheat = QLabel("?l＝小写字母（a-z，一格一位）\n?u＝大写字母（A-Z）\n"
            "?d＝数字（0-9，比如生日、电话尾数）\n?s＝符号（!@# 等）\n?a＝上面全部混在一起\n"
            "例子：?d?d?d?d?d?d?d?d＝试遍 8 位数字；?l?l?l?l?d?d＝4 个小写字母加 2 个数字；"
            "位数越长越慢，实际耗时取决于设备和记录；CPU 后端不支持掩码。", card)
        cheat.setObjectName("captureDescription")
        cheat.setWordWrap(True)
        layout.addWidget(cheat)
        root.addWidget(card)
        self.mask_edit.editingFinished.connect(self._mask_finished)

    def _mask_finished(self):
        """仅保存实际编辑，导入冻结导致的失焦不产生额外提交。"""
        if self._can_edit() and self.mask_edit.isModified():
            self.mask_edit.setModified(False)
            self.settingsChanged.emit()
