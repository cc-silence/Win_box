"""跑包目标列表：导入的握手文件、状态与最终密码。"""

from PySide6.QtCore import Qt, Signal, QSignalBlocker
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
)

from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.common_widgets.floating_feedback import FloatingFeedback
from modules.capture_services.privacy_mask import mask_text
from ..openwrt.privacy_header_view import EYE_COLOR_DARK, EYE_COLOR_LIGHT, PrivacyHeaderView


_STATUS_TEXT = {
    "pending": "待跑",
    "running": "跑包中",
    "cracked": "已跑出",
    "failed": "失败",
    "exhausted": "已跑完",
}

_PASSWORD_COLUMN = 5
_NO_PASSWORD = "—"


class CrackTargetTable(QTableWidget):
    """展示跑包目标快照；选择行即默认操作对象，不直接启停任务。

    信号 deleteRequested 携带待删下标；
    retryRequested 携带重跑下标；clearFinishedRequested 清已完成。
    密码列单击复制（有密码才生效），复制后右下角悬浮提示。
    """

    deleteRequested = Signal(object)
    retryRequested = Signal(object)
    clearFinishedRequested = Signal()
    maskingChanged = Signal()
    checkedChanged = Signal(str, bool)

    HEADERS = ("序号", "状态", "信号", "格式", "路由器MAC", "最终密码")

    def __init__(self, parent=None):
        super().__init__(0, len(self.HEADERS), parent)
        self.setObjectName("crackTargetTable")
        self.setHorizontalHeaderLabels(self.HEADERS)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setShowGrid(False)
        self.setSortingEnabled(False)
        self.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self))
        self.setHorizontalScrollBar(AutoHideScrollBar(Qt.Horizontal, self))
        self.verticalHeader().setVisible(False)
        self._masked = {2: False, 4: False}
        self._privacy_header = PrivacyHeaderView(Qt.Horizontal, self)
        self.setHorizontalHeader(self._privacy_header)
        self._privacy_header.setSectionsClickable(True)
        self._privacy_header.set_eye_sections(self._masked)
        self._privacy_header.eyeClicked.connect(self._on_eye_clicked)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        for index, width in enumerate((52, 86, 150, 70, 220, 150)):
            self.setColumnWidth(index, width)
        self.itemClicked.connect(self._copy_password_on_click)
        self.itemChanged.connect(self._checked_changed)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_menu)
        self._targets = ()

    def set_light_theme(self, enabled):
        """跟随页面主题刷新眼睛描线。"""
        self._privacy_header.set_eye_color(EYE_COLOR_LIGHT if enabled else EYE_COLOR_DARK)

    def mask_state(self):
        """收集两列隐私偏好供配置保存。"""
        return {"mask_ssid_column": self._masked[2], "mask_bssid_column": self._masked[4]}

    def set_masked(self, mask_bssid=False, mask_ssid=False, notify=False):
        """回放隐私开关，只改显示，不改变目标与选择。"""
        self._masked = {2: bool(mask_ssid), 4: bool(mask_bssid)}
        for column, masked in self._masked.items():
            self._privacy_header.set_masked(column, masked)
        with QSignalBlocker(self):
            for row, target in enumerate(self._targets):
                for column, value in ((2, target.ssid or "（未知信号）"), (4, target.bssid or "—")):
                    item = self.item(row, column)
                    item.setText(mask_text(value, self._masked[column]))
                    item.setToolTip(item.text())
        if notify:
            self.maskingChanged.emit()

    def _on_eye_clicked(self, column):
        if column in self._masked:
            self._masked[column] = not self._masked[column]
            self.set_masked(self._masked[4], self._masked[2], notify=True)

    def set_targets(self, targets, passwords=None, busy=False):
        """按快照重建行；passwords 是 {hash_file: 明文}，只用于展示。"""

        blocker = QSignalBlocker(self)
        selected = {self._targets[row].hash_file for row in self.selected_indexes() if row < len(self._targets)}
        self._targets = tuple(targets or ())
        self._busy = busy
        secrets = passwords or {}
        current_rows = {row for row, target in enumerate(self._targets) if target.hash_file in selected}
        self.setRowCount(len(self._targets))
        for row, target in enumerate(self._targets):
            self._fill_row(row, target, secrets.get(target.hash_file, ""))
        from PySide6.QtCore import QItemSelection, QItemSelectionModel
        selection = QItemSelection()
        for row in sorted(current_rows):
            selection.select(self.model().index(row, 0), self.model().index(row, self.columnCount() - 1))
        self.selectionModel().select(selection, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)

    def _fill_row(self, row, target, password):
        values = (
            str(row + 1),
            _STATUS_TEXT.get(target.status, target.status),
            target.ssid or "（未知信号）",
            target.mode,
            target.bssid or "—",
            password if password else _NO_PASSWORD,
        )
        for column, text in enumerate(values):
            if column in self._masked:
                text = mask_text(text, self._masked[column])
            item = self.item(row, column)
            if item is None:
                item = QTableWidgetItem()
                self.setItem(row, column, item)
            item.setText(text)
            if column in self._masked:
                item.setToolTip(text)
            else:
                item.setToolTip(target.note or text)
            if column == 0:
                item.setTextAlignment(Qt.AlignCenter)
            item.setData(Qt.UserRole, target.hash_file)
            if column == 1:
                item.setFlags(Qt.ItemIsSelectable | (Qt.NoItemFlags if self._busy else Qt.ItemIsEnabled | Qt.ItemIsUserCheckable))
                item.setCheckState(Qt.Checked if target.selected else Qt.Unchecked)

    def _checked_changed(self, item):
        """勾选按文件身份传给服务，避免快照刷新后误指向旧行号。"""
        if item.column() == 1 and not self._busy:
            checked = item.checkState() == Qt.Checked
            if checked != self._targets[item.row()].selected:
                self.checkedChanged.emit(item.data(Qt.UserRole), checked)

    def selected_indexes(self):
        """返回选中行下标元组。"""

        return tuple(sorted({item.row() for item in self.selectedItems()}))

    def _copy_password_on_click(self, item):
        """单击密码列复制明文；占位符不触发。"""

        if item.column() != _PASSWORD_COLUMN:
            return
        text = item.text()
        if not text or text == _NO_PASSWORD:
            return
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        clipboard.setText(text)
        FloatingFeedback(self).show_feedback("密码已复制", "success")

    def _open_menu(self, position):
        from modules.dialog_theme import create_themed_menu, detect_light_theme

        indexes = self.selected_indexes()
        menu = create_themed_menu(self, detect_light_theme(self))
        delete_action = menu.addAction(f"删除选中（{len(indexes)}）") if indexes else None
        retry_action = menu.addAction(f"重新跑选中（{len(indexes)}）") if indexes else None
        menu.addSeparator()
        clear_action = menu.addAction("清空已跑出/已跑完")
        chosen = menu.exec(self.viewport().mapToGlobal(position))
        if chosen is None:
            return
        if chosen == delete_action:
            self.deleteRequested.emit(indexes)
        elif chosen == retry_action:
            self.retryRequested.emit(indexes)
        elif chosen == clear_action:
            self.clearFinishedRequested.emit()


__all__ = ["CrackTargetTable"]
