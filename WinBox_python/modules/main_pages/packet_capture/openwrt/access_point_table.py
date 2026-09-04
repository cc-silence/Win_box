"""OpenWrt 扫描结果和目标选择表格。"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QMenu, QTableWidget, QTableWidgetItem

from modules.capture_services.openwrt.models import AccessPointCaptureState
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.dialog_theme import create_themed_menu, detect_light_theme


class AccessPointTable(QTableWidget):
    """展示服务层 AP 快照并收集目标 BSSID。

    参数：parent 是常规抓包页面。信号 selectionChangedByUser 仅携带 BSSID 元组。
    副作用：只修改表格和选择模型，不直接修改配置或调用抓包服务。
    """

    selectionChangedByUser = Signal(object)
    columnWidthsChanged = Signal(object)
    HEADERS = ("状态", "路由器 Mac", "Wi-Fi 名称", "信号强度", "客户端", "WPS", "信道", "加密")

    def __init__(self, parent=None):
        super().__init__(0, len(self.HEADERS), parent)
        self.setObjectName("captureAccessPointTable")
        self.setHorizontalHeaderLabels(self.HEADERS)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setShowGrid(False)
        self.setSortingEnabled(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self))
        self.setHorizontalScrollBar(AutoHideScrollBar(Qt.Horizontal, self))
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        for index, width in enumerate((72, 150, 180, 88, 72, 80, 66, 100)):
            self.setColumnWidth(index, width)
        self._points = ()
        self._updating = False
        self._restoring_column_widths = False
        self.itemChanged.connect(self._on_item_changed)
        self.customContextMenuRequested.connect(self._open_context_menu)
        header.sectionResized.connect(self._column_width_changed)

    def set_column_widths(self, widths):
        """恢复用户保存的列宽；数量不完整或非法时保留当前默认宽度。"""

        if not isinstance(widths, (list, tuple)):
            return
        self._restoring_column_widths = True
        try:
            for index, width in enumerate(widths[: self.columnCount()]):
                try:
                    normalized = max(40, min(int(width), 600))
                except (TypeError, ValueError):
                    continue
                self.setColumnWidth(index, normalized)
        finally:
            self._restoring_column_widths = False

    def column_widths(self):
        """返回当前各列像素宽度，供页面保存到抓包配置。"""

        return [self.columnWidth(index) for index in range(self.columnCount())]

    def _column_width_changed(self, _index, _old_width, _new_width):
        """仅在用户拖动表头后通知保存，恢复配置时不触发重复写盘。"""

        if not self._restoring_column_widths:
            self.columnWidthsChanged.emit(self.column_widths())

    def set_access_points(self, access_points):
        """用不可变 AP 模型重建表格，并按 BSSID 保留用户选择。"""

        self._updating = True
        self.setSortingEnabled(False)
        self.setRowCount(0)
        self._points = tuple(access_points)
        for point in self._points:
            row = self.rowCount()
            self.insertRow(row)
            status_item = QTableWidgetItem(self._status_text(point.capture_state))
            status_item.setData(Qt.UserRole, point.bssid)
            status_item.setFlags(status_item.flags() | Qt.ItemIsUserCheckable)
            status_item.setCheckState(Qt.Checked if point.selected else Qt.Unchecked)
            status_item.setTextAlignment(Qt.AlignCenter)
            values = (
                status_item,
                self._item(point.bssid),
                self._item(point.ssid or "<隐藏网络>"),
                self._item("未知" if point.power is None else str(point.power), center=True),
                self._item(str(len(point.clients)), center=True),
                self._item(self._wps_text(point), center=True),
                self._item(str(point.channel or ""), center=True),
                self._item(point.encryption),
            )
            for column, item in enumerate(values):
                self.setItem(row, column, item)
        self.setSortingEnabled(True)
        self._updating = False

    @staticmethod
    def _item(text, center=False):
        item = QTableWidgetItem(str(text))
        if center:
            item.setTextAlignment(Qt.AlignCenter)
        return item

    @staticmethod
    def _status_text(state):
        return {
            AccessPointCaptureState.PENDING: "待处理",
            AccessPointCaptureState.PARTIAL: "部分结果",
            AccessPointCaptureState.CAPTURED: "已完成",
            AccessPointCaptureState.FAILED: "失败",
        }.get(state, "待处理")

    @staticmethod
    def _wps_text(point):
        if not point.wps_supported:
            return "不支持"
        return "已锁定" if point.wps_locked else "支持"

    def selected_bssids(self):
        """返回当前勾选的 BSSID 元组，不读取服务层。"""

        selected = []
        for row in range(self.rowCount()):
            item = self.item(row, 0)
            if item is not None and item.checkState() == Qt.Checked:
                selected.append(str(item.data(Qt.UserRole)))
        return tuple(selected)

    def _on_item_changed(self, item):
        if self._updating or item.column() != 0:
            return
        point = next((entry for entry in self._points if entry.bssid == item.data(Qt.UserRole)), None)
        if point is not None and item.checkState() == Qt.Checked:
            if point.encryption.upper() == "OPN" and point.ssid != "__hidden__":
                self._updating = True
                item.setCheckState(Qt.Unchecked)
                self._updating = False
        self.selectionChangedByUser.emit(self.selected_bssids())

    def _open_context_menu(self, pos):
        if not self._points:
            return
        menu = create_themed_menu(self, detect_light_theme(self))
        actions = (
            ("勾选所有可 Pin 的信号", self._select_wps),
            ("勾选所有有客户端的信号", self._select_clients),
            ("取消所有选择", lambda: self._select_matching(lambda _point: False)),
        )
        for text, callback in actions:
            action = QAction(text, menu)
            action.triggered.connect(callback)
            menu.addAction(action)
        menu.exec(self.viewport().mapToGlobal(pos))

    def _select_wps(self):
        self._select_matching(lambda point: point.wps_supported and not point.wps_locked)

    def _select_clients(self):
        self._select_matching(lambda point: bool(point.clients))

    def _select_matching(self, predicate):
        self._updating = True
        for row in range(self.rowCount()):
            item = self.item(row, 0)
            bssid = str(item.data(Qt.UserRole))
            point = next((entry for entry in self._points if entry.bssid == bssid), None)
            selectable = bool(point and not (point.encryption.upper() == "OPN" and point.ssid != "__hidden__"))
            item.setCheckState(Qt.Checked if selectable and predicate(point) else Qt.Unchecked)
        self._updating = False
        self.selectionChangedByUser.emit(self.selected_bssids())
