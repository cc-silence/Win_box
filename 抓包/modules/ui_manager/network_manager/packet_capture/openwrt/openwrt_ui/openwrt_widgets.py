import enum

import PySide6.QtGui
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QIcon, QFontMetrics, QAction
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QMenu

from message import Message


class OpenwrtWifiTree(QTreeWidget):
    reseted = Signal()

    class TreeType(enum.IntEnum):
        Global = enum.auto()
        Filter = enum.auto()

    class Icons(enum.IntEnum):
        Default = 0
        Captured = 1
        Approach = 2

    def __init__(self, context, tree_type=TreeType.Global, parent=None):
        super(OpenwrtWifiTree, self).__init__(parent)
        self.tree_type = tree_type
        self.context = context
        self._sort_index = None
        self._order = None

        self.icons = {
            'circle_blue': QIcon(':/icons/images/icons/circle_blue.png'),
            'circle_blueness': QIcon(':/icons/images/icons/circle_blueness.png'),
            'circle_green': QIcon(':/icons/images/icons/circle_green.png'),
        }
        self.unkown_icon = QIcon(":/icons/images/icons/unkown_small.png")
        self.ok_icon = QIcon(":/icons/images/icons/ok_small.png")
        self.setContextMenuPolicy(Qt.CustomContextMenu)

        self.setup_ui()
        self.slots()

    def slots(self):
        self.setSortingEnabled(True)
        self.customContextMenuRequested.connect(self.custom_context_menu)

        # self.header().setSectionsClickable(True)
        self.header().sectionClicked.connect(self.on_sort_items)
        self.itemClicked.connect(self.on_item_clicked)
        self.reseted.connect(self.reset_wifi_table)

    def setup_ui(self):
        self.header_labels = ['路由器Mac', 'wifi名称', '信号强度', '客户端', "WPS", '信道', '加密']
        self.index_map = dict(
            bssid=0,
            essid=1,
            power=2,
            client=3,
            wps=4,
            channel=5,
            privacy=6,
        )
        # privacy
        self.sections_scale = [0.2, 0.2, 0.1, 0.1, 0.1, 0.1, 0.1]

        self.setColumnCount(len(self.index_map))
        self.setHeaderLabels(self.header_labels)
        self.setRootIsDecorated(False)

    def add_item(self, wifi):
        item = QTreeWidgetItem(self)

        client_count = len(wifi['client']) if 'client' in wifi else 0

        item.setText(self.index_map['bssid'], wifi['bssid'])
        item.setText(self.index_map['essid'], wifi['essid'])
        item.setText(self.index_map['power'], wifi['power'])
        if wifi['wps']:
            if wifi['wps_locked']:
                item.setText(self.index_map['wps'], "已锁定")
            else:
                item.setText(self.index_map['wps'], "支持")
        else:
            item.setText(self.index_map['wps'], "不支持")
        item.setText(self.index_map['channel'], wifi['channel'])
        item.setText(self.index_map['client'], str(client_count))
        item.setText(self.index_map['privacy'], wifi['privacy'])
        if self.tree_type == self.TreeType.Filter:
            item.setCheckState(0, Qt.Unchecked)
        item.setData(0, Qt.UserRole, wifi)
        return item

    def set_tree_type(self, tree_type):
        if self.tree_type == tree_type:
            return
        self.tree_type = tree_type
        for index in range(self.topLevelItemCount()):
            item = self.topLevelItem(index)
            if self.tree_type == self.TreeType.Filter:
                state = item.data(0, Qt.CheckStateRole)
                if state != Qt.Unchecked and state is None:
                    item.setCheckState(0, Qt.Unchecked)
            else:
                item.setData(0, Qt.CheckStateRole, None)

    def update_item(self, wifi):
        item = None
        for i in range(self.topLevelItemCount()):
            top_item = self.topLevelItem(i)
            if top_item.text(0) == wifi['bssid']:
                item = top_item
                break
        if not item:
            item = self.add_item(wifi)

        if wifi['wps']:
            if wifi['wps_locked']:
                item.setText(self.index_map['wps'], "已锁定")
            else:
                item.setText(self.index_map['wps'], "支持")
        else:
            item.setText(self.index_map['wps'], "不支持")

        if wifi['captured'] == self.Icons.Captured:
            item.setIcon(0, self.icons['circle_green'].pixmap(16, 16))
        elif wifi['captured'] == self.Icons.Approach:
            item.setIcon(0, self.icons['circle_blueness'].pixmap(16, 16))
        else:
            item.setIcon(0, self.icons['circle_blue'].pixmap(16, 16))
        item.setData(0, Qt.UserRole, wifi)

    def items_by_table(self, wifi_table):
        for bssid, data in wifi_table.items():
            self.update_item(data)

    def clear(self) -> None:
        self.reseted.emit()
        super().clear()

    def resizeEvent(self, event: PySide6.QtGui.QResizeEvent):
        super(OpenwrtWifiTree, self).resizeEvent(event)

        # 更新表头的列宽
        width = self.width() - 15
        sections = self.sections_scale
        font_metrics = QFontMetrics(self.font())
        sizes = []
        for column, section in enumerate(sections):
            column_widths = []
            pad = 0
            if column == 0:
                pad = 72
            elif column == 5:
                pad = 10
            for row in range(self.topLevelItemCount()):
                item = self.topLevelItem(row)
                text = item.text(column)

                header_width = font_metrics.size(Qt.TextExpandTabs, self.header_labels[column], 0).width() + 10
                text_width = font_metrics.horizontalAdvance(text) + pad
                column_widths.append(max(header_width, text_width))
            if column_widths:
                column_width = max(column_widths)
            else:
                column_width = int(width * section)
            sizes.append(column_width)
            self.header().resizeSection(column, column_width)

    def on_sort_items(self, index):
        order = Qt.SortOrder.AscendingOrder
        if self._sort_index == index:
            if order == self._order:
                order = Qt.SortOrder.DescendingOrder
        self.sortItems(index, order)
        self._sort_index = index
        self._order = order

    def on_item_clicked(self, item: QTreeWidgetItem, colum: int):
        if colum != 0:
            return

        is_checked = bool(item.checkState(colum) == Qt.Checked)
        wifi = item.data(0, Qt.UserRole)
        if is_checked:
            if wifi['privacy'] == 'OPN' and wifi['essid'] != '__hidden__':
                item.setCheckState(0, Qt.Unchecked)
                Message.warning("此信号没有密码，不需要破解！")
                is_checked = False

        wifi['use'] = is_checked
        wifi_info = self.context.wifi_table.get(wifi['bssid'])
        if wifi_info:
            wifi_info['use'] = is_checked

    def reset_wifi_table(self):
        for wifi in self.context.wifi_table.values():
            wifi['use'] = False

    def custom_context_menu(self, pos):
        if self.tree_type == self.TreeType.Global:
            return
        menu = QMenu(self)
        select_all_wps = QAction("勾选所有可Pin的信号")
        select_all_wps.triggered.connect(self.select_all_wps_item)
        menu.addAction(select_all_wps)

        select_all_client = QAction("勾选所有客户端的信号")
        select_all_client.triggered.connect(self.select_all_client_item)
        menu.addAction(select_all_client)

        cancel_select = QAction("取消所有选择")
        cancel_select.triggered.connect(self.cancel_select)
        menu.addAction(cancel_select)

        menu.exec(self.mapToGlobal(pos))

    def select_all_wps_item(self):
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            wifi = item.data(0, Qt.UserRole)

            if wifi['privacy'] == 'OPN' and wifi['essid'] != '__hidden__':
                continue
            if wifi['wps'] and not wifi['wps_locked']:
                item.setCheckState(0, Qt.Checked)
            else:
                item.setCheckState(0, Qt.Unchecked)
            self.itemClicked.emit(item, 0)

    def select_all_client_item(self):
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            wifi = item.data(0, Qt.UserRole)
            if wifi['privacy'] == 'OPN' and wifi['essid'] != '__hidden__':
                continue

            if wifi['client']:
                item.setCheckState(0, Qt.Checked)
            else:
                item.setCheckState(0, Qt.Unchecked)
            self.itemClicked.emit(item, 0)

    def cancel_select(self):
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            item.setCheckState(0, Qt.Unchecked)
            self.itemClicked.emit(item, 0)


class OpenwrtGlobalWifiTree(OpenwrtWifiTree):
    def __init__(self, context, parent=None):
        super(OpenwrtGlobalWifiTree, self).__init__(context, OpenwrtWifiTree.TreeType.Global, parent)


class OpenwrtFilterWifiTree(OpenwrtWifiTree):
    def __init__(self, context, parent=None):
        super(OpenwrtFilterWifiTree, self).__init__(context, OpenwrtWifiTree.TreeType.Filter, parent)
