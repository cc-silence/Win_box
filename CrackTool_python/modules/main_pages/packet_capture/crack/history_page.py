"""Completed networks, backed by independent history rather than the active queue."""
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from modules.display_privacy import PrivacyLabel as QLabel
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog
from modules.dialog_theme import create_themed_menu, detect_light_theme
from modules.main_pages.page_action_buttons import create_page_text_button
from .crack_target_table import CrackTargetTable, _GROUP_ROLE


class HistoryTargetTable(CrackTargetTable):
    def __init__(self, parent=None):
        super().__init__(parent, read_only=True)
        self.setColumnHidden(6, True)
        self._sort_column = 1
        self._descending = False
        self.header().setSortIndicator(1, Qt.AscendingOrder)
        self.header().setSortIndicatorShown(True)

    def _open_menu(self, position):
        item = self.itemAt(position)
        if item is not None and not item.isSelected():
            self.clearSelection()
            item.setSelected(True)
        groups = tuple(node.data(0, Qt.UserRole) for node in self.selectedItems() if node.data(0, _GROUP_ROLE))
        ids = self.selected_target_ids()
        menu = create_themed_menu(self, detect_light_theme(self))
        delete = menu.addAction("删除选中的文件夹及记录" if groups else "删除选中记录")
        delete.setEnabled(bool(groups or ids))
        menu.addSeparator()
        expand = menu.addAction("展开全部文件夹")
        collapse = menu.addAction("折叠全部文件夹")
        try:
            chosen = menu.exec(self.viewport().mapToGlobal(position))
            if chosen == delete and delete.isEnabled():
                self.groupDeleteRequested.emit(groups, ids)
            elif chosen in (expand, collapse):
                self.set_all_groups_expanded(chosen == expand)
        finally:
            menu.deleteLater()

    def _sort_clicked(self, column):
        if column not in (1, 4):
            return
        self._descending = not self._descending if column == self._sort_column else False
        self._sort_column = column
        self.header().setSortIndicator(column, Qt.DescendingOrder if self._descending else Qt.AscendingOrder)
        self.header().setSortIndicatorShown(True)
        key = (lambda target: target.status) if column == 1 else (
            lambda target: bool(self._passwords.get(target.target_id)))
        targets = sorted(self._targets, key=key, reverse=self._descending)
        loose = iter(target.target_id for target in targets if not target.group_id)
        groups = {group.group_id for group in self._groups}
        roots = tuple(identity if identity in groups else next(loose) for identity in self._root_order)
        self.set_targets(targets, self._passwords, groups=self._groups, root_order=roots)


class CrackHistoryPage(QWidget):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.history = service.history
        self.light_theme = detect_light_theme(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        toolbar = QHBoxLayout()
        self.summary = QLabel(self)
        self.summary.setObjectName("captureDescription")
        self.summary.setWordWrap(True)
        toolbar.addWidget(self.summary, 1)
        self.clear_button = create_page_text_button(self, "清除所有记录",
            "只清除跑包记录，不删除原始包、结果文件和当前跑包名单。")
        self.clear_button.clicked.connect(lambda: self.delete_records(clear=True))
        toolbar.addWidget(self.clear_button)
        layout.addLayout(toolbar)
        self.table = HistoryTargetTable(self)
        self.table.set_light_theme(self.light_theme)
        self.table.deleteRequested.connect(lambda ids: self.delete_records(ids))
        self.table.groupDeleteRequested.connect(lambda groups, ids: self.delete_records(ids, groups))
        layout.addWidget(self.table, 1)
        self.history.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        targets = tuple(replace(self.history.target(record),
            completed_preset_ids=tuple(record.get("completed_preset_names", record.get("completed_preset_ids", ()))))
            for record in self.history.records)
        passwords = {record["target_id"]: record.get("final_password", "") for record in self.history.records}
        self.table.set_targets(targets, passwords, groups=self.history.groups, root_order=self.history.root_order)
        self.summary.setText(self.history.error or f"共 {len(targets)} 条记录；导入时自动跳过已跑过的信号。")
        self.clear_button.setEnabled(bool(targets) and not self.history.error)

    def delete_records(self, identities=(), group_ids=(), *, clear=False):
        ids, groups = set(identities), set(group_ids)
        wanted = tuple(record["target_id"] for record in self.history.records
                       if clear or record["target_id"] in ids or record["group_id"] in groups)
        if not wanted:
            return
        title = "清除所有记录" if clear else "删除跑包记录"
        dialog = ConfirmDialog(title, f"删除 {len(wanted)} 条跑包记录？\n"
            "原始包、结果文件和当前跑包名单不变。删除后可重新导入这些信号。", self)
        try:
            if dialog.exec() != dialog.Accepted:
                return
            # Freeze only the confirmed records; completions arriving during the dialog stay safe.
            warning = self.history.delete(wanted)
            if warning:
                MessageDialog("记录已保存", warning, self).exec()
        except (OSError, ValueError) as exc:
            MessageDialog("删除失败", str(exc) + "。记录未清空，请检查存储目录。", self).exec()
        finally:
            dialog.deleteLater()

    def dispose(self):
        self.history.changed.disconnect(self.refresh)
        self.table._passwords.clear()
        self.table.clear()
