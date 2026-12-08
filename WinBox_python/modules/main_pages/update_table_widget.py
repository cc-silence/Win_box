"""更新表格保留完整行数据，只为视口附近的行创建按钮和选包菜单。"""

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QStyledItemDelegate, QTableWidget

from .update_package_cell_factory import install_update_package_cells, install_update_package_control
from .update_status_widget_factory import install_update_status_cell


class _UpdateCellDelegate(QStyledItemDelegate):
    """保留完整表格文本，但有选择控件时只绘制控件里的文件名。"""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if self.parent().indexWidget(index) is not None:
            option.text = ''


class UpdateTableWidget(QTableWidget):
    """根据显示、尺寸和滚动事件同步单元格控件，不使用定时器。

    参数：page 提供现有按钮操作、主题和缩放。行数据由 register_update_row 登记；
    批量登记后调用 refresh_visible_cells。文件名和时间仍保留为普通表格项，
    只有操作控件随视口创建和释放，后台队列不依赖这些控件的存活。
    """

    def __init__(self, page):
        super().__init__(page)
        self._page = page
        self._update_rows = {}
        self._control_rows = set()
        self._syncing_cells = False
        self.setItemDelegate(_UpdateCellDelegate(self))
        self.viewport().installEventFilter(self)

    def register_update_row(self, row_data):
        """登记已追加的行，保留文本和扫描时间，不立即创建操作控件。"""
        self._update_rows[row_data['row']] = row_data
        install_update_package_cells(self._page, row_data, with_widgets=False)

    def refresh_update_status(self, row_data):
        """可见行立即回显状态；隐藏行在下次显示时读取最新数据。"""
        if row_data['row'] in self._control_rows:
            install_update_status_cell(self._page, row_data)

    def _rows_near_viewport(self):
        """计算视口和上下各一行的范围；隐藏标签不持有操作控件。"""
        if not self.isVisible() or not self.rowCount() or self.viewport().height() <= 0:
            return set()
        first = self.rowAt(0)
        if first < 0:
            return set()
        last = self.rowAt(self.viewport().height() - 1)
        if last < 0:
            last = self.rowCount() - 1
        return set(range(max(0, first - 1), min(self.rowCount(), last + 2))) & self._update_rows.keys()

    def refresh_visible_cells(self):
        """滚动时增量创建新进入视口的控件，释放离开视口的控件。"""
        if self._syncing_cells:
            return
        self._syncing_cells = True
        try:
            wanted = self._rows_near_viewport()
            for row in self._control_rows - wanted:
                self.removeCellWidget(row, 1)
                self.removeCellWidget(row, 3)
            for row in sorted(wanted - self._control_rows):
                data = self._update_rows[row]
                install_update_package_control(self._page, data)
                install_update_status_cell(self._page, data)
            self._control_rows = wanted
        finally:
            self._syncing_cells = False

    def eventFilter(self, watched, event):
        """视口改变后使用已完成的几何信息，不排队重复重建。"""
        if watched is self.viewport() and event.type() in (QEvent.Resize, QEvent.Show, QEvent.Hide):
            self.refresh_visible_cells()
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_visible_cells()

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self.refresh_visible_cells()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.refresh_visible_cells()
