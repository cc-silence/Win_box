"""清理页专用分类树：总选、分类三态和统计回显。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QAbstractItemView, QHeaderView
from modules.cleanup_services.catalog import SPECS
from modules.common_widgets.spaced_item_delegate import SpacedItemDelegate
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar

GROUPS = (
    ('系统垃圾', ('user_temp','system_temp','reports','dumps','windows_thumbnails','rdp_cache','internet_temp','downloaded_programs','delivery_cache','recycle')),
    ('浏览器缓存', ('chrome','edge','firefox','brave','vivaldi','opera')),
    ('聊天软件', ('signal_cache','signal_updates','signal_media','signal_stickers','simplex_cache','simplex_media')),
    ('软件与下载缓存', ('winbox_packages','sp_download_cache','pip','npm','vscode','uv')),
    ('图形缓存', ('directx','nvidia','intel')),
    ('更新与驱动残留', ('system_updates','defender_cleanup','old_drivers')),
    ('自定义清理', ('custom_paths',)),
)


class CleanupTree(QTreeWidget):
    """复用 Qt 原生三态勾选；叶子节点以稳定业务键定位，不依赖行号。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('systemCleanupTable')
        self.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self))
        self.setHorizontalScrollBar(AutoHideScrollBar(Qt.Horizontal, self))
        self.setColumnCount(5)
        self.setHeaderLabels(['清理项目', '文件数量', '扫描大小', '状态', '说明'])
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setItemDelegate(SpacedItemDelegate(self,show_focus_rect=False))
        self.setUniformRowHeights(True)
        self.header().setSectionResizeMode(QHeaderView.Interactive)
        self.header().setSectionResizeMode(4,QHeaderView.Stretch)
        self.header().setMinimumSectionSize(50)
        self.setWordWrap(False)
        self.items, self.groups = {}, []
        self.root = QTreeWidgetItem(self,['全选'])
        self._make_group(self.root)
        specs = {s.key:s for s in SPECS}
        for title, keys in GROUPS:
            group = QTreeWidgetItem(self.root,[title])
            self._make_group(group)
            self.groups.append(group)
            for key in keys:
                spec = specs[key]
                item = QTreeWidgetItem(group,[spec.title,'—','—','待扫描',spec.hint])
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                item.setData(0,Qt.UserRole,key)
                item.setCheckState(0,Qt.Checked if spec.recommended else Qt.Unchecked)
                for col in range(5):
                    item.setToolTip(col,spec.hint + ("\n" + spec.warning if spec.warning else ""))
                self.items[key] = item
        if set(self.items) != set(specs):
            raise ValueError('Cleanup groups must cover the entire catalog')
        self.expandAll()
        self._editable = True

    def _make_group(self, item):
        item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
        item.setCheckState(0,Qt.Unchecked)
        font=item.font(0);font.setBold(True);item.setFont(0,font)

    def checked_keys(self):
        return [s.key for s in SPECS if self.items[s.key].checkState(0)==Qt.Checked]

    def select_all(self, selected):
        self.root.setCheckState(0,Qt.Checked if selected else Qt.Unchecked)

    def set_editable(self, editable):
        """任务执行期间保留滚动和折叠，仅关闭勾选修改。"""
        editable = bool(editable)
        if self._editable == editable:
            return
        previous=self.blockSignals(True)
        try:
            for item in [self.root,*self.groups,*self.items.values()]:
                flags=item.flags()
                item.setFlags(flags | Qt.ItemIsUserCheckable if editable else flags & ~Qt.ItemIsUserCheckable)
            self._editable = editable
        finally:
            self.blockSignals(previous)

    def reset_stats(self, state):
        for item in self.items.values():
            item.setText(1,'—');item.setText(2,'—');item.setText(3,state)
        for item in [self.root,*self.groups]:
            item.setText(1,'');item.setText(2,'')
