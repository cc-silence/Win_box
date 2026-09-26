"""跑包目标列表：导入的握手文件、状态与最终密码。"""

from dataclasses import replace
from modules.display_privacy import controller_for

from PySide6.QtCore import Qt, Signal, QSignalBlocker, QItemSelectionModel, QRect, QPoint, QEvent, QSize
from PySide6.QtGui import QColor, QPalette, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QTableWidget,
    QTreeWidget, QTreeWidgetItem,
    QStyledItemDelegate, QStyle, QStyleOption, QStyleOptionViewItem,
    QRubberBand,
)

from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.common_widgets.floating_feedback import FloatingFeedback
from modules.common_widgets.checkbox_paint import CheckboxPaintController
from modules.capture_services.privacy_mask import mask_text
from modules.icon_utils import get_theme_icon
from modules.ui_scale_manager import UiScaleManager
from modules.common_widgets.spaced_item_delegate import SpacedItemDelegate
from ..openwrt.privacy_header_view import EYE_COLOR_DARK, EYE_COLOR_LIGHT, PrivacyHeaderView


_STATUS_TEXT = {
    "pending": "待跑",
    "running": "跑包中",
    "waiting": "等待下一轮预设",
    "cracked": "已跑出",
    "failed": "失败",
    "exhausted": "已跑完",
    "interrupted": "未跑完",
}

_PASSWORD_COLUMN = 4
_NO_PASSWORD = "—"
_REAL_PASSWORD_ROLE = Qt.UserRole + 2
_GROUP_ROLE = Qt.UserRole + 3
_ROW_TONE_ROLE = Qt.UserRole + 5


class ActiveTargetDelegate(SpacedItemDelegate):
    """活动行使用 QSS 调色板，选中和悬停均保留可读绿色。"""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.state &= ~QStyle.State_HasFocus
        if index.column() == 1 and index.parent().isValid():
            option.rect.adjust(16, 0, 0, 0)
        if not index.data(Qt.UserRole + 1):
            return
        if option.state & QStyle.State_Selected:
            return
        view = self.parent()
        palette_widget = view.row_tone_palette(index.data(_ROW_TONE_ROLE))
        if palette_widget is None:
            return
        palette_widget.ensurePolished()
        palette = palette_widget.palette()
        option.state &= ~(QStyle.State_Selected | QStyle.State_MouseOver | QStyle.State_HasFocus)
        option.state |= QStyle.State_Enabled
        option.features &= ~QStyleOptionViewItem.Alternate
        option.backgroundBrush = palette.brush(QPalette.Window)
        option.palette.setColor(QPalette.Text, palette.color(QPalette.WindowText))
        # 使用调色板载体绘制，避免表格的普通 item QSS 再次覆盖活动行背景。
        option.widget = palette_widget
        option.styleObject = palette_widget

    def paint(self, painter, option, index):
        option = QStyleOptionViewItem(option)
        option.state &= ~QStyle.State_HasFocus
        if index.data(_GROUP_ROLE):
            self.initStyleOption(option, index)
            view = self.parent()
            arrow = view.group_arrow_rect(index)
            background = QStyleOptionViewItem(option)
            background.features &= ~(QStyleOptionViewItem.HasDisplay | QStyleOptionViewItem.HasDecoration)
            background.text = ""
            view.style().drawControl(QStyle.CE_ItemViewItem, background, painter, view)
            branch = QStyleOption()
            branch.initFrom(view)
            branch.rect = arrow
            branch.palette.setColor(QPalette.ButtonText, option.palette.color(QPalette.Text))
            if index.model().hasChildren(index):
                view.style().drawPrimitive(QStyle.PE_IndicatorArrowDown if view.isExpanded(index)
                                          else QStyle.PE_IndicatorArrowRight, branch, painter, view)
            option.features &= ~QStyleOptionViewItem.HasCheckIndicator
            option.rect = view.group_content_rect(index)
            view.style().drawControl(QStyle.CE_ItemViewItem, option, painter, view)
            return
        sequence = index.column() == 0 and not index.data(_GROUP_ROLE)
        child_status = index.column() == 1 and index.parent().isValid()
        if not sequence and not child_status and not index.data(Qt.UserRole + 1):
            return super().paint(painter, option, index)
        view = self.parent()
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        if sequence:
            # 序号使用完整表头列宽，树缩进只属于分组；裁剪边界仍留在本列。
            styled.rect.setLeft(view.header().sectionViewportPosition(0))
            styled.rect.setWidth(view.header().sectionSize(0))
        widget = styled.widget or view
        # 无分组时状态列是顶层行，child_status 为假；只要是已跑出行的状态列就锁定绘制。
        # 注意不能去掉 HasCheckIndicator：文字排版依赖勾选缩进，去掉后“已跑出”会左移到
        # 圆圈底下；保留原生绘制，再用同槽灰色圆圈不透明盖掉，文字位置完全不动。
        locked = (not view.read_only and index.column() == 1
                  and index.data(_ROW_TONE_ROLE) == "cracked")
        painter.save()
        painter.setClipRect(option.rect if child_status else styled.rect, Qt.IntersectClip)
        if child_status:
            # 状态列留出引导线；复选框绘制和命中共用代理的缩进矩形。
            background = QStyleOptionViewItem(styled)
            background.rect = option.rect
            background.text = ""
            background.features &= ~QStyleOptionViewItem.HasCheckIndicator
            widget.style().drawControl(QStyle.CE_ItemViewItem, background, painter, widget)
            guide = QRect(option.rect)
        widget.style().drawControl(QStyle.CE_ItemViewItem, styled, painter, widget)
        if locked:
            self._paint_locked_indicator(painter, view, widget, styled, index)
        if child_status:
            painter.setPen(styled.palette.color(QPalette.Mid))
            x, y = guide.left() + 7, guide.center().y()
            bottom = guide.bottom() if index.row() + 1 < index.model().rowCount(index.parent()) else y
            painter.drawLine(x, guide.top(), x, bottom)
            painter.drawLine(x, y, x + 6, y)
        painter.restore()

    def _paint_locked_indicator(self, painter, view, widget, styled, index):
        """已跑出行的状态勾选已不可选，在此手绘灰色圆圈让用户一眼区分。

        原生 indicator 只看勾选值不看是否可勾选，不处理的话已跑出行和普通未勾选
        行长得一样。这里沿用公共 QSS 的 14px 圆形槽位不透明盖掉，只换灰色填充和
        边框；两种主题各一套灰，不新增图标资源，不碰文字、选中和悬停绘制。
        """
        probe = QStyleOptionViewItem(styled)
        probe.features |= QStyleOptionViewItem.HasCheckIndicator
        rect = widget.style().subElementRect(
            QStyle.SE_ItemViewItemCheckIndicator, probe, widget)
        if rect.isEmpty():
            return
        light = getattr(view, "_light_theme", None)
        if light is None:
            from modules.dialog_theme import detect_light_theme
            light = detect_light_theme(view)
        if light:
            fill, border = QColor("#dfe3e8"), QColor("#b3bac3")
        else:
            fill, border = QColor("#3a4048"), QColor("#565e68")
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(border, 1))
        painter.setBrush(fill)
        painter.drawEllipse(rect.adjusted(0, 0, -1, -1))
        painter.restore()


class CrackTargetTable(QTreeWidget):
    """展示跑包目标快照；选择行即默认操作对象，不直接启停任务。

    目标操作信号携带稳定 target_id，分组节点不充当目标；
    clearFinishedRequested 清已完成。
    密码列单击复制（有密码才生效），复制后右下角悬浮提示。
    """

    deleteRequested = Signal(object)
    retryRequested = Signal(object)
    clearFinishedRequested = Signal(str)
    clearHistoryRequested = Signal(object)
    exportRequested = Signal(object)
    maskingChanged = Signal()
    privacyDisplayChanged = Signal()
    checkedChanged = Signal(str, bool)
    filesDropped = Signal(object)
    groupChecked = Signal(str, bool)
    passwordStatusSelected = Signal(bool)
    groupExpanded = Signal(str, bool)
    groupAction = Signal(str, str)
    selectionGroupRequested = Signal(object)
    groupDeleteRequested = Signal(object, object)
    dropRejected = Signal(str)
    targetsMoved = Signal(object, str, str)
    groupsMoved = Signal(object, str)
    sortRequested = Signal(int, bool, object)

    HEADERS = ("序号", "状态", "信号", "路由器MAC", "最终密码", "命中字典", "已跑字典预设")

    def __init__(self, parent=None, *, commit_checks=None, read_only=False):
        super().__init__(parent)
        self.read_only = bool(read_only)
        self._privacy = controller_for(self)
        self.setColumnCount(len(self.HEADERS))
        self.setObjectName("crackTargetTable")
        UiScaleManager.for_widget(self).bind_metrics(self, icon_size=18)
        self.setHeaderLabels(self.HEADERS)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setSortingEnabled(False)
        self.setAcceptDrops(not self.read_only)
        self.setDragEnabled(not self.read_only)
        self.setDragDropMode(QAbstractItemView.NoDragDrop if self.read_only else QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setUniformRowHeights(False)
        self.setRootIsDecorated(False)
        self.setTreePosition(0)
        self.setIndentation(12)
        self.setDropIndicatorShown(False)
        self._drop_line = None
        self._sort_column = -1
        self._descending = False
        self._items = {}
        self._groups = ()
        self._root_order = ()
        self._passwords = {}
        self._preset_names = {}
        self._busy = False
        self._light_theme = None
        self._maintenance_only = False
        self._commit_checks = commit_checks
        self._paint_changes = {}
        self._pending_snapshot = None
        self.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self))
        self.setHorizontalScrollBar(AutoHideScrollBar(Qt.Horizontal, self))
        self._masked = {2: False, 3: False}
        self._privacy_header = PrivacyHeaderView(Qt.Horizontal, self)
        self.setHeader(self._privacy_header)
        self._privacy_header.setSectionsClickable(True)
        self._privacy_header.set_eye_sections(self._masked)
        self._privacy_header.eyeClicked.connect(self._on_eye_clicked)
        header = self.header()
        header.sectionClicked.connect(self._sort_clicked)
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setStretchLastSection(True)
        for index, width in ((0, 52), (1, 112), (2, 150), (4, 150)):
            self.setColumnWidth(index, width)
        self.itemClicked.connect(self._copy_password_on_click)
        self.itemChanged.connect(self._checked_changed)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_menu)
        self._targets = ()
        self._batch_target_ids = frozenset()
        self._running_palette = QTableWidget(self)
        self._running_palette.setObjectName("crackRunningRowPalette")
        self._running_palette.hide()
        self._cracked_palette = QTableWidget(self)
        self._cracked_palette.setObjectName("crackCrackedRowPalette")
        self._cracked_palette.hide()
        self.setItemDelegate(ActiveTargetDelegate(self))
        self.itemExpanded.connect(lambda item: self.groupExpanded.emit(item.data(0, Qt.UserRole), True))
        self.itemCollapsed.connect(lambda item: self.groupExpanded.emit(item.data(0, Qt.UserRole), False))
        self.checkbox_paint = CheckboxPaintController(
            self, column=lambda index: 0 if index.siblingAtColumn(0).data(_GROUP_ROLE) else 1,
            can_edit=lambda _index: not self._busy and not self.read_only,
            on_finished=self._paint_finished)
        self._selection_band = QRubberBand(QRubberBand.Rectangle, self.viewport())
        self._selection_band.setObjectName("crackSelectionBand")
        self._selection_band.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._selection_origin = None
        self.viewport().installEventFilter(self)
        self.installEventFilter(self)
        self.model().modelAboutToBeReset.connect(self._cancel_selection_band)
        self.model().rowsAboutToBeRemoved.connect(self._cancel_selection_band)
        self.verticalScrollBar().valueChanged.connect(self._update_selection_band)
        self.horizontalScrollBar().valueChanged.connect(self._update_selection_band)
        self._base_column_widths = [self.columnWidth(i) for i in range(self.columnCount())]
        self._column_scale = 100
        self._status_minimum_width = 112
        self._mac_width = 0
        header.sectionResized.connect(self._keep_column_widths)
        self._update_column_widths()
        self.setColumnHidden(5, not self.read_only)
        if self._privacy is not None:
            self._privacy.changed.connect(self._refresh_display_privacy)
            self._refresh_display_privacy()

    def row_tone_palette(self, tone):
        """返回状态行专用调色板，避免普通表格 QSS 覆盖整行状态色。"""
        return {"running": self._running_palette, "cracked": self._cracked_palette}.get(str(tone or ""))

    def _update_column_widths(self):
        """按当前字体和样式约束状态列，并为完整 MAC 固定留宽。"""
        option = QStyleOptionViewItem()
        option.initFrom(self)
        option.rect = QRect(0, 0, 1000, 40)
        option.features = QStyleOptionViewItem.HasDisplay | QStyleOptionViewItem.HasCheckIndicator
        indicator = self.style().subElementRect(QStyle.SE_ItemViewItemCheckIndicator, option, self)
        text_width = max(self.fontMetrics().horizontalAdvance(text) for text in _STATUS_TEXT.values())
        scale = UiScaleManager.for_widget(self)
        self._status_minimum_width = max(scale.px(112), text_width + indicator.width() + scale.px(32))
        self.initViewItemOption(option)
        option.features = QStyleOptionViewItem.HasDisplay
        metrics = self.fontMetrics()
        widest = max("0123456789ABCDEF", key=metrics.horizontalAdvance)
        option.text = ":".join([widest * 2] * 6)
        text_width = max(metrics.horizontalAdvance("AA:BB:CC:DD:EE:FF"),
                         metrics.horizontalAdvance(option.text))
        content_width = self.style().sizeFromContents(
            QStyle.CT_ItemViewItem, option, QSize(text_width, metrics.height()), self).width()
        # 公共表头已在尺寸提示中包含随缩放变化的眼睛槽，不能重复预留。
        header_width = self.header().sectionSizeHint(3)
        self._mac_width = max(content_width, header_width)
        with QSignalBlocker(self.header()):
            for column, width in enumerate(self._base_column_widths):
                minimum = self.header().sectionSizeHint(column)
                desired = max(round(width * scale.global_scale / 100), minimum)
                if column == 1:
                    desired = max(desired, self._status_minimum_width)
                elif column == 3:
                    desired = self._mac_width
                self.setColumnWidth(column, desired)
        self._column_scale = scale.global_scale
        self.setIndentation(scale.px(12))

    def refresh_scale(self):
        """从逻辑列宽重算，不累计放大；保留用户手动调整的宽度。"""
        self._update_column_widths()

    def _keep_column_widths(self, column, _old, width):
        """保留状态最小宽度，MAC 不接受外部列宽覆盖，其余列保持原样。"""
        if column != 3:
            self._base_column_widths[column] = width * 100 / self._column_scale
        if column == 1 and width < self._status_minimum_width:
            with QSignalBlocker(self.header()):
                self.setColumnWidth(1, self._status_minimum_width)
        elif column == 3 and self._mac_width and width != self._mac_width:
            with QSignalBlocker(self.header()):
                self.header().resizeSection(3, self._mac_width)

    def changeEvent(self, event):
        super().changeEvent(event)
        if hasattr(self, "_status_minimum_width") and event.type() in (
                QEvent.FontChange, QEvent.ApplicationFontChange, QEvent.StyleChange):
            self._update_column_widths()

    def _cancel_selection_band(self, *_args):
        """仅结束行范围反馈，不改变行选择或勾选状态。"""
        self._selection_origin = None
        self._selection_band.hide()

    def _update_selection_band(self, *_args):
        """滚动后以内容坐标还原按下点，矩形始终裁剪在 viewport 内。"""
        if self._selection_origin is None or not self._selection_band.isVisible():
            return
        start = self._selection_origin - QPoint(self.horizontalOffset(), self.verticalOffset())
        bounds = self.viewport().rect()
        start = QPoint(max(bounds.left(), min(start.x(), bounds.right())),
                       max(bounds.top(), min(start.y(), bounds.bottom())))
        end = QPoint(max(bounds.left(), min(self._selection_end.x(), bounds.right())),
                     max(bounds.top(), min(self._selection_end.y(), bounds.bottom())))
        self._selection_band.setGeometry(QRect(start, end).normalized())

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Hide, QEvent.UngrabMouse, QEvent.Leave,
                            QEvent.WindowDeactivate, QEvent.EnabledChange):
            self._cancel_selection_band()
        elif event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self._cancel_selection_band()
            self.stopAutoScroll()
            self.setState(QAbstractItemView.NoState)
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        """未选行及修饰键手势交给 Qt 范围选择，已选行保留原生移动。"""
        if event.button() == Qt.RightButton and self.itemAt(event.position().toPoint()) is None:
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            self._cancel_selection_band()
            index = self.indexAt(event.position().toPoint())
            if index.data(_GROUP_ROLE) and self.group_arrow_rect(index).contains(event.position().toPoint()):
                self.setExpanded(index, not self.isExpanded(index))
                event.accept()
                return
            item = self.itemAt(event.position().toPoint())
            self.setDragEnabled(bool(item and item.isSelected() and not self._busy and not self.read_only
                                     and not event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)))
            if not self.dragEnabled() and not self._busy:
                self._selection_end = event.position().toPoint()
                self._selection_origin = self._selection_end + QPoint(self.horizontalOffset(), self.verticalOffset())
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._cancel_selection_band()
        super().mouseReleaseEvent(event)
        self.setDragEnabled(not self._busy and not self.read_only)

    def mouseMoveEvent(self, event):
        if not event.buttons() & Qt.LeftButton:
            self._cancel_selection_band()
        if event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            self.setDragEnabled(False)
        super().mouseMoveEvent(event)
        if (self._selection_origin is not None and event.buttons() & Qt.LeftButton
                and self.state() == QAbstractItemView.DragSelectingState
                and (event.position().toPoint() + QPoint(self.horizontalOffset(), self.verticalOffset())
                     - self._selection_origin).manhattanLength() >= QApplication.startDragDistance()
                and not self.checkbox_paint.active):
            self._selection_end = event.position().toPoint()
            self._selection_band.show()
            self._update_selection_band()

    def drawRow(self, painter, option, index):
        """活动背景覆盖整行，包括树缩进；单元格仍由原生代理绘制。"""
        option = QStyleOptionViewItem(option)
        option.state &= ~QStyle.State_HasFocus
        if index.data(Qt.UserRole + 1):
            palette_widget = self.row_tone_palette(index.data(_ROW_TONE_ROLE))
            if palette_widget is not None:
                palette_widget.ensurePolished()
                painter.fillRect(option.rect, palette_widget.palette().brush(QPalette.Window))
        super().drawRow(painter, option, index)

    def group_arrow_rect(self, index):
        """展开绘制与点击共用实际主题复选框之后的矩形。"""
        if self.read_only:
            rect = self.visualRect(index)
            scale = UiScaleManager.for_widget(self)
            side = scale.px(11)
            return QRect(rect.left() + (scale.px(18) - side) // 2,
                         rect.center().y() - side // 2, side, side)
        check = self.checkbox_paint.indicator_rect(index)
        option = QStyleOptionViewItem()
        self.initViewItemOption(option)
        self.itemDelegate().initStyleOption(option, index)
        option.features &= ~QStyleOptionViewItem.HasCheckIndicator
        option.rect = self.group_content_rect(index)
        icon = self.style().subElementRect(QStyle.SE_ItemViewItemDecoration, option, self)
        center = (check.right() + icon.left()) // 2
        return QRect(center - 5, (check.center().y() + icon.center().y()) // 2 - 5, 11, 11)

    def group_content_rect(self, index):
        """固定预留箭头槽，再由样式计算图标位置，使两侧空隙一致。"""
        rect = self.visualRect(index)
        if self.read_only:
            rect.setLeft(rect.left() + UiScaleManager.for_widget(self).px(18))
        else:
            rect.setLeft(self.checkbox_paint.indicator_rect(index).right() + 18)
        return rect

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete:
            if (not self._busy or self._maintenance_only) and not self.checkbox_paint.active:
                groups = tuple(item.data(0, Qt.UserRole) for item in self.selectedItems() if item.data(0, _GROUP_ROLE))
                if groups:
                    self.groupDeleteRequested.emit(groups, self.selected_target_ids())
                else:
                    self.deleteRequested.emit(self.selected_target_ids())
            event.accept()
            return
        super().keyPressEvent(event)

    def _drop_location(self, point):
        """叶节点只允许前后插入，组中央表示追加组内。"""
        item = self.itemAt(point)
        if item is None:
            return None, QAbstractItemView.OnViewport
        rect = self.visualItemRect(item)
        if not item.data(0, _GROUP_ROLE):
            position = QAbstractItemView.AboveItem if point.y() < rect.center().y() else QAbstractItemView.BelowItem
        else:
            margin = max(2, min(12, rect.height() // 4))
            position = (QAbstractItemView.AboveItem if point.y() < rect.top() + margin else
                        QAbstractItemView.BelowItem if point.y() > rect.bottom() - margin else QAbstractItemView.OnItem)
        selected = self.selectedItems()
        if selected and all(node.data(0, _GROUP_ROLE) for node in selected):
            item = item.parent() or item
            position = QAbstractItemView.BelowItem if position == QAbstractItemView.BelowItem else QAbstractItemView.AboveItem
        return item, position

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_line is not None:
            painter = QPainter(self.viewport())
            painter.setPen(self.palette().color(QPalette.Highlight))
            left, y = self._drop_line
            painter.drawLine(left, y, self.viewport().width() - 1, y)
            painter.end()

    def dragLeaveEvent(self, event):
        self._drop_line = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def _paint_finished(self):
        """提交本手势去重后的目标值；快照回放负责保存失败时回滚。"""
        changes, self._paint_changes = self._paint_changes, {}
        pending, self._pending_snapshot = self._pending_snapshot, None
        if changes and not self._busy:
            if self._commit_checks is not None:
                if not self._commit_checks(changes):
                    self.set_targets(*(pending or (self._targets, self._passwords, self._busy, self._groups, self._root_order)))
                return
            for identity, checked in changes.items():
                self.checkedChanged.emit(identity, checked)
        if pending is not None:
            self.set_targets(*pending)

    def _sort_clicked(self, column):
        if (self._busy and column != 1) or self.checkbox_paint.active or column not in (1, 4):
            return
        self._descending = not self._descending if column == self._sort_column else False
        self._sort_column = column
        self.header().setSortIndicator(column, Qt.DescendingOrder if self._descending else Qt.AscendingOrder)
        self.header().setSortIndicatorShown(True)
        # Display sorting must not depend on a successful disk transaction.
        self.set_targets(self._targets, self._passwords, self._busy, self._groups, self._root_order)
        if not self._busy and not self.read_only:
            self.sortRequested.emit(column, self._descending, dict(self._passwords))

    def _drop_paths(self, event):
        """只接收外部本地文件 URL，正文校验留给现有后台导入。"""
        if (self._busy and not self._maintenance_only) or event.source() is self or not event.mimeData().hasUrls():
            return ()
        urls = event.mimeData().urls()
        if not urls or any(not url.isLocalFile() or url.host() for url in urls):
            return ()
        # 拖动期间不访问磁盘；文件夹、权限和格式都交给后台逐项报告。
        return tuple(url.toLocalFile() for url in urls)

    def dragEnterEvent(self, event):
        if event.source() is self and not self._busy:
            return super().dragEnterEvent(event)
        if event.source() is not self and event.mimeData().hasUrls():
            self.checkbox_paint.cancel()
        if self._drop_paths(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()
            if event.type() == QEvent.DragEnter:
                self.dropRejected.emit("当前无法导入，请等待正在运行的任务结束，并拖入本地文件或文件夹。")

    def dragMoveEvent(self, event):
        if event.source() is self and not self._busy:
            super().dragMoveEvent(event)
            self._drop_line = None
            if event.isAccepted():
                item, position = self._drop_location(event.position().toPoint())
                rect = self.visualItemRect(item) if item else self.viewport().rect()
                left = 0
                if item and position == QAbstractItemView.OnItem:
                    left = self.indentation()
                if (item and position in (QAbstractItemView.OnItem, QAbstractItemView.BelowItem)
                        and item.isExpanded() and item.childCount()):
                    rect = self.visualItemRect(item.child(item.childCount() - 1))
                self._drop_line = (left, rect.top() if position == QAbstractItemView.AboveItem else rect.bottom())
            self.viewport().update()
            return
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        self._drop_line = None
        self.viewport().update()
        if self.checkbox_paint.active:
            event.ignore()
            return
        if event.source() is self and not self._busy:
            items = self.selectedItems()
            destination, position = self._drop_location(event.position().toPoint())
            self._sort_column = -1
            self.header().setSortIndicatorShown(False)
            below = position == QAbstractItemView.BelowItem
            if items and all(item.data(0, _GROUP_ROLE) for item in items):
                group = destination.parent() if destination and destination.parent() else destination
                before = group.data(0, Qt.UserRole) if group else ""
                if group and below:
                    following = self.topLevelItem(self.indexOfTopLevelItem(group) + 1)
                    before = following.data(0, Qt.UserRole) if following else ""
                self.groupsMoved.emit(tuple(item.data(0, Qt.UserRole) for item in items), before)
            elif items and all(not item.data(0, _GROUP_ROLE) for item in items):
                group = (destination if destination.data(0, _GROUP_ROLE) else destination.parent()) if destination else None
                before = destination.data(0, Qt.UserRole) if destination and not destination.data(0, _GROUP_ROLE) else ""
                if destination and destination.data(0, _GROUP_ROLE) and position in (
                        QAbstractItemView.AboveItem, QAbstractItemView.BelowItem):
                    # 文件夹中央接收入组，边缘插入顶层，不能把根节点拖放强制解释为入组。
                    group = None
                    following = self.topLevelItem(self.indexOfTopLevelItem(destination) + 1) if below else destination
                    before = following.data(0, Qt.UserRole) if following else ""
                elif before and below:
                    following = (group.child(group.indexOfChild(destination) + 1) if group else
                                 self.topLevelItem(self.indexOfTopLevelItem(destination) + 1))
                    before = following.data(0, Qt.UserRole) if following else ""
                self.targetsMoved.emit(tuple(item.data(0, Qt.UserRole) for item in items),
                                       group.data(0, Qt.UserRole) if group else "", before)
            event.setDropAction(Qt.IgnoreAction)
            event.accept()
            return
        paths = self._drop_paths(event)
        if paths:
            self.filesDropped.emit(paths)
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def set_light_theme(self, enabled):
        """跟随页面主题刷新眼睛描线。"""
        self._light_theme = bool(enabled)
        self._privacy_header.set_eye_color(EYE_COLOR_LIGHT if enabled else EYE_COLOR_DARK)
        self._folder_icon = get_theme_icon(":/icons/images/icons/cil-folder-open.png", enabled)
        with QSignalBlocker(self):
            for group in self._groups:
                self._items[group.group_id].setIcon(0, self._folder_icon)
        self.viewport().update()

    def mask_state(self):
        """收集两列隐私偏好供配置保存。"""
        return {"mask_ssid_column": self._masked[2], "mask_bssid_column": self._masked[3]}

    def display_mask_state(self):
        forced = bool(self._privacy and self._privacy.enabled)
        return {"mask_ssid_column": forced or self._masked[2],
                "mask_bssid_column": forced or self._masked[3]}

    def _display_text(self, value):
        return self._privacy.text(value) if self._privacy is not None else str(value)

    def _refresh_display_privacy(self):
        self._rendered_content = None
        self.set_targets(self._targets, self._passwords, self._busy, self._groups, self._root_order)
        self.set_masked(self._masked[3], self._masked[2])

    def set_masked(self, mask_bssid=False, mask_ssid=False, notify=False):
        """回放隐私开关，只改显示，不改变目标与选择。"""
        self._masked = {2: bool(mask_ssid), 3: bool(mask_bssid)}
        forced = bool(self._privacy and self._privacy.enabled)
        for column, masked in self._masked.items():
            self._privacy_header.set_masked(column, forced or masked)
        with QSignalBlocker(self):
            for target in self._targets:
                for column, value in ((2, target.ssid or "（未知信号）"), (3, target.bssid or "—")):
                    item = self._items[target.target_id]
                    item.setText(column, mask_text(value, forced or self._masked[column]))
                    item.setToolTip(column, item.text(column))
        if notify:
            self.maskingChanged.emit()
        self.privacyDisplayChanged.emit()

    def _on_eye_clicked(self, column):
        if self._privacy is not None and self._privacy.enabled:
            return
        if column in self._masked:
            self._masked[column] = not self._masked[column]
            self.set_masked(self._masked[3], self._masked[2], notify=True)

    def set_targets(self, targets, passwords=None, busy=False, groups=None, root_order=(), *, batch_target_ids=None):
        """整批回放期间暂停绘制，避免每个单元格变更立即触发布局。"""
        # 父页面暂停绘制不等于本控件主动禁用，不能把继承状态永久写回。
        updates = not self.testAttribute(Qt.WA_ForceUpdatesDisabled)
        was_busy = self._busy
        was_sorted = self._sort_column
        self.setUpdatesEnabled(False)
        try:
            if batch_target_ids is not None:
                self._batch_target_ids = frozenset(batch_target_ids)
            if not busy:
                self._batch_target_ids = frozenset()
            self._apply_targets(targets, passwords, busy, groups, root_order)
        finally:
            self.setUpdatesEnabled(updates)
        if was_busy and not busy and was_sorted in (1, 4):
            # 跑包中点的排序之前只改了表格显示；队列结束回到空闲后，把这次显示顺序
            # 走已有 sortRequested 通道提交给服务落盘，下次跑包就按新顺序跑。
            # 放在 _apply_targets 之后：它内部有 QSignalBlocker，在里面 emit 会被吞掉。
            self.sortRequested.emit(was_sorted, self._descending, dict(self._passwords))

    def _apply_targets(self, targets, passwords=None, busy=False, groups=None, root_order=()):
        """按快照重建行；passwords 只用于展示，由公共入口冻结绘制。"""
        if busy:
            self._cancel_selection_band()
        if self.checkbox_paint.active:
            self._busy = busy
            self._pending_snapshot = (tuple(targets or ()), passwords, busy, groups, root_order)
            if busy:
                self.checkbox_paint.cancel()
            return
        blocker = QSignalBlocker(self)
        targets = tuple(targets or ())
        groups = tuple(groups or ())
        content = (targets, dict(passwords or {}), busy,
                   tuple(replace(group, expanded=False) for group in groups), tuple(root_order),
                   self._sort_column, self._descending, tuple(self._preset_names.items()), self._batch_target_ids)
        if (self._items and getattr(self, "_structure", None) is not None
                and content == getattr(self, "_rendered_content", None)):
            # 展开状态回放不重填叶节点，也不重算勾选、排序和选择。
            self._groups = groups
            updates = not self.testAttribute(Qt.WA_ForceUpdatesDisabled)
            self.setUpdatesEnabled(False)
            try:
                changed = False
                for group in groups:
                    item = self._items[group.group_id]
                    if item.isExpanded() != group.expanded:
                        item.setExpanded(group.expanded)
                        changed = True
                if changed:
                    self.doItemsLayout()
            finally:
                self.setUpdatesEnabled(updates)
            return
        selected = {item.data(0, Qt.UserRole) for item in self.selectedItems()}
        current = self.currentItem().data(0, Qt.UserRole) if self.currentItem() else ""
        current_column = self.currentColumn()
        self._targets = tuple(targets or ())
        self._busy = busy
        secrets = passwords or {}
        self._passwords = dict(secrets)
        self._groups = tuple(groups or ())
        from modules.crack_services.target_groups import ordered_targets, target_root_order
        self._root_order = target_root_order(self._targets, self._groups, root_order)
        if self._sort_column in (1, 4):
            # 运行中只排序显示副本，不能重排后台按索引冻结的执行队列。
            if self._sort_column == 1:
                targets = sorted(self._targets, key=lambda target: target.status, reverse=self._descending)
            else:
                def password(target):
                    return secrets.get(target.target_id, secrets.get(target.hash_file, ""))
                known = [target for target in self._targets if password(target)]
                missing = [target for target in self._targets if not password(target)]
                targets = sorted(known, key=password, reverse=self._descending) + missing
            ungrouped = iter(target.target_id for target in targets if not target.group_id)
            group_ids = {group.group_id for group in self._groups}
            self._root_order = tuple(identity if identity in group_ids else next(ungrouped)
                                     for identity in self._root_order)
            self._targets = ordered_targets(targets, self._groups, self._root_order)
        structure = (self._root_order, tuple((t.target_id, t.group_id) for t in self._targets))
        if structure != getattr(self, "_structure", None):
            # 结构事务只重新挂接现有节点，稳定身份保留控件对象和当前交互引用。
            previous_items = self._items
            for item in previous_items.values():
                if item.childCount():
                    item.takeChildren()
            while self.topLevelItemCount():
                self.takeTopLevelItem(0)
            identities = (*self._root_order, *(t.target_id for t in self._targets))
            self._items = {identity: previous_items[identity] if identity in previous_items else QTreeWidgetItem()
                           for identity in identities}
            for identity in self._root_order:
                self.addTopLevelItem(self._items[identity])
            for target in self._targets:
                if target.group_id:
                    self._items[target.group_id].addChild(self._items[target.target_id])
            self._structure = structure
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if not busy and not self.read_only:
            flags |= Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled | Qt.ItemIsUserCheckable
        members_by_group = {}
        for target in self._targets:
            members_by_group.setdefault(target.group_id, []).append(target)
        for group in self._groups:
            item = self._items[group.group_id]
            item.setData(0, Qt.UserRole, group.group_id)
            item.setData(0, _GROUP_ROLE, True)
            item.setFlags(flags)
            members = members_by_group.get(group.group_id, ())
            checked = sum(t.selected for t in members)
            item.setFirstColumnSpanned(True)
            item.setText(0, self._display_text(f"{group.name} ({len(members)})"))
            item.setToolTip(0, item.text(0))
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
            if not hasattr(self, "_folder_icon"):
                from modules.dialog_theme import detect_light_theme
                self._folder_icon = get_theme_icon(":/icons/images/icons/cil-folder-open.png", detect_light_theme(self))
            item.setIcon(0, self._folder_icon)
            if self.read_only:
                item.setData(0, Qt.CheckStateRole, None)
            else:
                item.setCheckState(0, Qt.Checked if members and checked == len(members) else Qt.PartiallyChecked if checked else Qt.Unchecked)
            item.setExpanded(group.expanded)
        for row, target in enumerate(self._targets):
            self._fill_row(row, target, secrets.get(target.target_id, secrets.get(target.hash_file, "")))
        for identity, item in self._items.items():
            item.setSelected(identity in selected)
        if current in self._items:
            self.setCurrentItem(self._items[current], current_column, QItemSelectionModel.NoUpdate)
        self.doItemsLayout()
        self._rendered_content = content

    def _fill_row(self, row, target, password):
        batch_running = target.status == "running" and target.target_id in self._batch_target_ids
        tone = target.status if target.status in {"running", "cracked"} and not batch_running else ""
        values = (
            str(row + 1),
            "批量跑包中" if batch_running else target.progress.title
            if target.status == "waiting" and target.progress.title in {
                "等待下一字典", "等待下一轮", "等待掩码", "等待本轮结束", "等待重新分批"}
            else _STATUS_TEXT.get(target.status, target.status),
            target.ssid or "（未知信号）",
            target.bssid or "—",
            password if password else "未找到密码" if target.status == "exhausted" else _NO_PASSWORD,
            target.found_dictionary or _NO_PASSWORD,
            "、".join(self._preset_names.get(identity, identity) for identity in target.completed_preset_ids) or _NO_PASSWORD,
        )
        for column, text in enumerate(values):
            if column in self._masked:
                text = mask_text(text, self._masked[column] or bool(self._privacy and self._privacy.enabled))
            item = self._items[target.target_id]
            text = self._display_text(text) if column != _PASSWORD_COLUMN else text
            item.setText(column, text)
            if column in self._masked:
                item.setToolTip(column, text)
            else:
                item.setToolTip(column, self._display_text(target.note or text))
            if column == 0:
                item.setTextAlignment(column, Qt.AlignCenter)
            item.setData(column, Qt.UserRole, target.target_id)
            item.setData(column, Qt.UserRole + 1, bool(tone))
            item.setData(column, _ROW_TONE_ROLE, tone)
            if column == _PASSWORD_COLUMN:
                item.setData(column, _REAL_PASSWORD_ROLE, password)
            if column == 1:
                flags = (Qt.ItemIsSelectable | Qt.ItemIsEnabled | (Qt.NoItemFlags if self._busy or self.read_only or target.status == "cracked" else Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled))
                # setFlags 会触发视图布局；值不变时跳过，避免突发完成时级联。
                if item.flags() != flags:
                    item.setFlags(flags)
                if self.read_only:
                    item.setData(column, Qt.CheckStateRole, None)
                else:
                    item.setCheckState(column, Qt.Unchecked if target.status == "cracked" else Qt.Checked if target.selected else Qt.Unchecked)

    def _checked_changed(self, item, column):
        """勾选按目标身份传给服务，避免快照刷新后误指向旧行号。"""
        if column == (0 if item.data(0, _GROUP_ROLE) else 1) and not self._busy and not self.read_only:
            checked = item.checkState(column) == Qt.Checked
            identity = item.data(0, Qt.UserRole)
            if self.checkbox_paint.active:
                if item.data(0, _GROUP_ROLE):
                    # 整组涂选只重算一次三态，避免每个子项都扫描整个组。
                    with QSignalBlocker(self):
                        for row in range(item.childCount()):
                            child = item.child(row)
                            before = child.checkState(1)
                            self.checkbox_paint.paint_index(self.indexFromItem(child, 1))
                            if child.checkState(1) != before:
                                self._paint_changes[child.data(0, Qt.UserRole)] = child.checkState(1) == Qt.Checked
                else:
                    self._paint_changes[identity] = checked
                group = item if item.data(0, _GROUP_ROLE) else item.parent()
                if group is not None:
                    with QSignalBlocker(self):
                        count = sum(group.child(row).checkState(1) == Qt.Checked for row in range(group.childCount()))
                        group.setCheckState(0, Qt.Checked if count == group.childCount() and count else
                                            Qt.PartiallyChecked if count else Qt.Unchecked)
                return
            if item.data(0, _GROUP_ROLE):
                self.groupChecked.emit(identity, checked)
            else:
                self.checkedChanged.emit(identity, checked)

    def selected_target_ids(self):
        """返回选中目标 ID 元组，不包含分组节点。"""

        return tuple(item.data(0, Qt.UserRole) for item in self.selectedItems() if not item.data(0, _GROUP_ROLE))

    def _copy_password_on_click(self, item, column):
        """单击密码列复制明文；占位符不触发。"""

        if column != _PASSWORD_COLUMN:
            return
        text = item.data(column, _REAL_PASSWORD_ROLE)
        if not text:
            return
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        clipboard.setText(text)
        FloatingFeedback(self).show_feedback("密码已复制", "success")

    def _open_menu(self, position):
        from modules.dialog_theme import create_themed_menu, detect_light_theme

        if self.checkbox_paint.active:
            return
        item = self.itemAt(position)
        if item is not None and not item.isSelected():
            self.clearSelection()
            item.setSelected(True)
        indexes = self.selected_target_ids()
        menu = create_themed_menu(self, detect_light_theme(self))
        if item is not None and item.data(0, _GROUP_ROLE):
            group_id = item.data(0, Qt.UserRole)
            selected_groups = tuple(node.data(0, Qt.UserRole) for node in self.selectedItems()
                                    if node.data(0, _GROUP_ROLE))
            actions = {}
            for action, text in (("rename", "重命名分组"), ("fold", "折叠/展开"),
                                 ("expand_all", "展开全部文件夹"), ("collapse_all", "折叠全部文件夹"),
                                 ("delete", "删除分组及组内信号"), ("start", "开始组内全部待跑目标"),
                                 ("export_passwords", "导出已跑出的信号密码")):
                if action == "export_passwords":
                    menu.addSeparator()
                entry = menu.addAction(text)
                entry.setEnabled(not self._busy or action in {"fold", "expand_all", "collapse_all"} or
                                 (action == "delete" and self._maintenance_only))
                actions[entry] = action
            chosen = menu.exec(self.viewport().mapToGlobal(position))
            if chosen in actions and chosen.isEnabled():
                action = actions[chosen]
                if action == "fold":
                    current = self._items.get(group_id)
                    if current is not None:
                        current.setExpanded(not current.isExpanded())
                elif action == "expand_all":
                    self.set_all_groups_expanded(True)
                elif action == "collapse_all":
                    self.set_all_groups_expanded(False)
                elif action == "delete" and (not self._busy or self._maintenance_only):
                    self.groupDeleteRequested.emit(selected_groups, indexes)
                elif not self._busy:
                    self.groupAction.emit(action, group_id)
            return
        if item is not None:
            delete_action = menu.addAction(f"删除选中（{len(indexes)}）")
            menu.addSeparator()
        for checked, text in ((True, "全部勾选"), (False, "取消全部勾选")):
            entry = menu.addAction(text)
            entry.setEnabled(not self._busy)
            entry.triggered.connect(lambda _checked=False, value=checked: self._check_all(value))
        check_action = menu.addAction("勾选所有未跑出密码的信号")
        check_action.setToolTip("勾选所有未跑出密码的信号，并取消其他信号的勾选。")
        check_action.setEnabled(not self._busy)
        check_action.triggered.connect(lambda: self.passwordStatusSelected.emit(False) if not self._busy else None)
        entry = menu.addAction("勾选所有未跑完和待跑的信号")
        entry.setEnabled(not self._busy)
        entry.setToolTip("只修改复选框，不改变行高亮；其他状态的信号取消勾选。")
        entry.triggered.connect(lambda: self._check_statuses(("pending", "interrupted")))
        if item is None:
            menu.addSeparator()
            for expanded, text in ((True, "展开全部文件夹"), (False, "折叠全部文件夹")):
                entry = menu.addAction(text)
                entry.setEnabled(bool(self._groups))
                entry.triggered.connect(lambda _checked=False, value=expanded: self.set_all_groups_expanded(value))
            menu.addSeparator()
            entry = menu.addAction("新建分组")
            entry.setEnabled(not self._busy)
            entry.triggered.connect(lambda: self.groupAction.emit("add", "") if not self._busy else None)
            menu.exec(self.viewport().mapToGlobal(position))
            return
        menu.addSeparator()
        create_action = menu.addAction("以选中的信号新建分组")
        create_action.setEnabled(bool(indexes) and not self._busy)
        create_action.triggered.connect(lambda: self.selectionGroupRequested.emit(self.selected_target_ids())
                                       if not self._busy and self.selected_target_ids() else None)
        move_menu = menu.addMenu("移动到分组")
        move_menu.setEnabled(not self._busy)
        destinations = [("", "未分组"), *((g.group_id, g.name) for g in self._groups)]
        moves = {move_menu.addAction(self._display_text(name)): group_id for group_id, name in destinations}
        menu.addSeparator()
        retry_action = menu.addAction(f"清除选中信号的状态（{len(indexes)}）")
        history_action = menu.addAction(f"清除已跑字典预设记录（{len(indexes)}）")
        menu.addSeparator()
        export_action = menu.addAction(f"导出包（{len(indexes)}）…")
        for action in (delete_action, retry_action, history_action):
            if action:
                action.setEnabled(not self._busy or (action is delete_action and self._maintenance_only))
        chosen = menu.exec(self.viewport().mapToGlobal(position))
        if chosen is None or not chosen.isEnabled():
            return
        if chosen == delete_action and (not self._busy or self._maintenance_only):
            self.deleteRequested.emit(indexes)
        elif chosen == retry_action and not self._busy:
            self.retryRequested.emit(indexes)
        elif chosen == history_action and not self._busy:
            self.clearHistoryRequested.emit(indexes)
        elif chosen == export_action:
            self.exportRequested.emit(indexes)
        elif chosen in moves and not self._busy:
            self.targetsMoved.emit(indexes, moves[chosen], "")

    def set_all_groups_expanded(self, expanded):
        """批量更新视图；空组 ID 通知服务一次保存全部组的展开状态。"""
        if self.checkbox_paint.active:
            return
        expanded = bool(expanded)
        changed = any(self._items[group.group_id].isExpanded() != expanded for group in self._groups)
        if not changed:
            return
        updates = not self.testAttribute(Qt.WA_ForceUpdatesDisabled)
        self.setUpdatesEnabled(False)
        try:
            with QSignalBlocker(self):
                for group in self._groups:
                    self._items[group.group_id].setExpanded(expanded)
                self.doItemsLayout()
            self.groupExpanded.emit("", expanded)
        finally:
            self.setUpdatesEnabled(updates)

    def _check_all(self, checked):
        """所有状态的真实叶节点共用一次勾选事务，不改变高亮选择。"""
        if self._busy or self.checkbox_paint.active:
            return
        self._paint_changes = {target.target_id: bool(checked) and target.status != "cracked" for target in self._targets}
        self._paint_finished()

    def _check_selected(self, checked):
        """仅提交高亮叶节点的勾选值，复用批量保存及失败回放。"""
        if self._busy or self.checkbox_paint.active:
            return
        self._paint_changes = {identity: bool(checked) for identity in self.selected_target_ids()}
        self._paint_finished()

    def _select_password_status(self, cracked):
        """菜单期间也复核忙碌状态，禁止与涂选手势交错提交。"""
        if not self._busy and not self.checkbox_paint.active:
            self.clearSelection()
            for target in self._targets:
                self._items[target.target_id].setSelected((target.status == "cracked") == bool(cracked))

    def _check_statuses(self, statuses):
        """勾选菜单复用涂选的批量提交入口，不改变行选择和计算记录。"""
        if self._busy or self.checkbox_paint.active:
            return
        self._paint_changes = {target.target_id: target.status in statuses and target.status != "cracked" for target in self._targets}
        self._paint_finished()


__all__ = ["CrackTargetTable"]
