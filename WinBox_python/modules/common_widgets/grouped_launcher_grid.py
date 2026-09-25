"""开始菜单式的一层分组启动器网格。"""

from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QPoint, Qt, Signal
from PySide6.QtGui import QDrag, QIcon
from PySide6.QtWidgets import QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from modules.ui_scale_manager import UiScaleManager


GRID_ITEM_WIDTH = 132
GRID_ITEM_HEIGHT = 84
GRID_ICON_SIZE = 36


def launcher_tile_metrics(width=GRID_ITEM_WIDTH, height=GRID_ITEM_HEIGHT, icon_size=GRID_ICON_SIZE, label_height=28):
    """创建公共启动器卡片尺寸配置。

    参数：width/height 是卡片固定尺寸；icon_size 是图标边长；label_height 是名称区高度。
    返回值：包含四个整数的字典。
    副作用：无。
    调用限制：宽卡片适合常用设置，接近正方形卡片适合快捷命令和常用文件。
    """
    return {
        "width": int(width),
        "height": int(height),
        "icon_size": int(icon_size),
        "label_height": int(label_height),
    }


class GroupedLauncherTile(QFrame):
    """分组启动器网格中的普通项目或分组卡片。

    参数：node 是页面传入的简单字典，包含 id、kind、name、icon 和 tooltip；parent 是网格。
    返回值：可点击、拖拽的固定尺寸卡片。
    副作用：只发送用户交互信号，不读写配置、不执行目标。
    调用限制：kind 只能是 item 或 group，分组的 preview_icons 最多使用四个图标。
    """

    clicked = Signal(str, str)
    double_clicked = Signal(str, str)
    context_requested = Signal(str, str, object)

    def __init__(self, node, parent=None):
        """保存节点数据后创建卡片内容。"""
        super().__init__(parent)
        self.node = node
        self._drag_start = QPoint()
        self._icon_labels = []
        self._name_label = None
        self._preview = None
        self._setup_ui()
        self.refresh_scale()

    def _setup_ui(self):
        """绘制项目图标或分组四图预览，以及固定高度名称。"""
        is_group = self.node["kind"] == "group"
        metrics = self.node.get("metrics", launcher_tile_metrics())
        width = int(metrics["width"])
        height = int(metrics["height"])
        icon_size = int(metrics["icon_size"])
        label_height = int(metrics["label_height"])
        self.setObjectName(self.node.get("object_name", "groupedLauncherGroupTile" if is_group else "groupedLauncherItemTile"))
        self.setFixedSize(width, height)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(self.node.get("tooltip", self.node["name"]))
        self.setEnabled(not self.node.get("disabled", False))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(2)
        layout.addStretch(1)
        if is_group:
            preview = QFrame(self)
            self._preview = preview
            preview.setObjectName(self.node.get("preview_object_name", "groupedLauncherGroupPreview"))
            preview.setFixedSize(icon_size + 8, icon_size + 8)
            preview.setAttribute(Qt.WA_TransparentForMouseEvents)
            preview_layout = QGridLayout(preview)
            preview_layout.setContentsMargins(3, 3, 3, 3)
            preview_layout.setSpacing(1)
            for index, icon in enumerate(self.node.get("preview_icons", [])[:4]):
                label = QLabel(preview)
                label.setAlignment(Qt.AlignCenter)
                preview_size = max(12, (icon_size - 6) // 2)
                label.setFixedSize(preview_size, preview_size)
                label.setPixmap(icon.pixmap(max(10, preview_size - 2), max(10, preview_size - 2)))
                self._icon_labels.append((label, icon, preview_size, max(10, preview_size - 2)))
                label.setAttribute(Qt.WA_TransparentForMouseEvents)
                preview_layout.addWidget(label, index // 2, index % 2)
            layout.addWidget(preview, 0, Qt.AlignHCenter)
        else:
            label = QLabel(self)
            label.setObjectName(self.node.get("icon_object_name", "groupedLauncherItemIcon"))
            label.setAlignment(Qt.AlignCenter)
            label.setFixedSize(icon_size, icon_size)
            label.setPixmap(self.node.get("icon", QIcon()).pixmap(icon_size, icon_size))
            self._icon_labels.append((label, self.node.get("icon", QIcon()), icon_size, icon_size))
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            layout.addWidget(label, 0, Qt.AlignHCenter)
        if self.node.get("show_label", True):
            name = QLabel(self.node["name"], self)
            self._name_label = name
            name.setObjectName(self.node.get("label_object_name", "groupedLauncherItemName"))
            name.setAlignment(Qt.AlignCenter)
            name.setWordWrap(True)
            name.setFixedHeight(label_height)
            name.setAttribute(Qt.WA_TransparentForMouseEvents)
            layout.addWidget(name, 0, Qt.AlignHCenter)
        layout.addStretch(1)

    def refresh_scale(self):
        """从原始卡片档位同步缩放图标、两行文字和留白，不改变节点或拖拽语义。"""
        scale = UiScaleManager.for_widget(self)
        metrics = self.node.get("metrics", launcher_tile_metrics())
        label_height = scale.px(metrics["label_height"])
        if self._name_label is not None:
            label_height = max(label_height, 2 * self._name_label.fontMetrics().lineSpacing())
            self._name_label.setFixedHeight(label_height)
        extra = max(0, label_height - scale.px(metrics["label_height"]))
        self.setFixedSize(scale.px(metrics["width"]), scale.px(metrics["height"]) + extra)
        self.layout().setContentsMargins(*([scale.px(4)] * 4))
        self.layout().setSpacing(scale.px(2))
        if self._preview is not None:
            side = scale.px(metrics["icon_size"] + 8)
            self._preview.setFixedSize(side, side)
            self._preview.layout().setContentsMargins(*([scale.px(3)] * 4))
            self._preview.layout().setSpacing(scale.px(1))
        for label, icon, box, image in self._icon_labels:
            label.setFixedSize(scale.px(box), scale.px(box))
            label.setPixmap(icon.pixmap(scale.px(image), scale.px(image)))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange) and self.layout() is not None and hasattr(self, "_icon_labels"):
            self.refresh_scale()

    def mousePressEvent(self, event):
        """记录起点并通知页面项目被点击。"""
        if event.button() == Qt.LeftButton:
            self._drag_start = event.position().toPoint()
            self.clicked.emit(self.node["kind"], self.node["id"])
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """拖过系统阈值后仅允许普通项目发起内部拖拽。"""
        if not self.node.get("draggable", True) or self.node["kind"] != "item" or not event.buttons() & Qt.LeftButton:
            return super().mouseMoveEvent(event)
        if (event.position().toPoint() - self._drag_start).manhattanLength() < QApplication.startDragDistance():
            return
        drag = QDrag(self)
        data = QMimeData()
        data.setData("application/x-winbox-shortcut-file-id", self.node["id"].encode("utf-8"))
        drag.setMimeData(data)
        drag.exec(Qt.MoveAction)

    def mouseDoubleClickEvent(self, event):
        """双击交给页面决定编辑项目或进入分组。"""
        if event.button() == Qt.LeftButton:
            self.double_clicked.emit(self.node["kind"], self.node["id"])
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        """把右键菜单的节点类型、ID 和全局坐标传给页面。"""
        self.context_requested.emit(self.node["kind"], self.node["id"], event.globalPos())
        event.accept()


class GroupedLauncherSeparator(QFrame):
    """分组启动器网格的整行分隔符，仅用于命令类视口显示。"""

    def __init__(self, name, parent=None):
        """创建左侧标题和右侧横线；不参与拖拽或点击。"""
        super().__init__(parent)
        self.setObjectName("groupedLauncherSeparator")
        self.setMinimumHeight(UiScaleManager.for_widget(self).px(30))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 3, 4, 3)
        layout.setSpacing(8)
        if name:
            label = QLabel(name, self)
            label.setObjectName("groupedLauncherSeparatorLabel")
            layout.addWidget(label)
        line = QFrame(self)
        line.setObjectName("groupedLauncherSeparatorLine")
        line.setFrameShape(QFrame.HLine)
        layout.addWidget(line, 1)


class GroupedLauncherGrid(QWidget):
    """支持一层分组、项目覆盖合组和资源管理器外部拖入的通用网格。

    参数：parent 是滚动区域内容控件。
    返回值：QWidget 子类，调用方通过 set_nodes() 提供节点，并连接交互信号处理业务。
    副作用：只刷新 Qt 卡片和发送信号，不保存配置或打开外部资源。
    调用限制：节点列表必须属于当前根网格或当前打开分组，不能混入嵌套组。
    """

    item_clicked = Signal(str)
    item_double_clicked = Signal(str)
    group_opened = Signal(str)
    group_context_requested = Signal(str, object)
    item_context_requested = Signal(str, object)
    merge_requested = Signal(str, str)
    move_requested = Signal(str, str)
    external_paths_dropped = Signal(object, str)

    def __init__(self, parent=None, allow_external_drop=True, open_group_on_click=False, tile_metrics=None):
        """创建自适应网格和拖放提示框。"""
        super().__init__(parent)
        self._nodes = []
        self._columns = 1
        self._scroll_viewport = None
        self._allow_external_drop = bool(allow_external_drop)
        self._open_group_on_click = bool(open_group_on_click)
        self._tile_metrics = dict(tile_metrics or launcher_tile_metrics())
        self.setAcceptDrops(self._allow_external_drop)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 12)
        self._layout.setSpacing(8)
        self._layout.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self._drop_target = QFrame(self)
        self._drop_target.setObjectName("groupedLauncherDropTarget")
        self._drop_target.hide()
        self.refresh_scale()

    def set_nodes(self, nodes):
        """设置当前视口的节点字典并重建网格。"""
        self._nodes = list(nodes)
        self._refresh()

    def resizeEvent(self, event):
        """按视口宽度计算列数，固定卡片不拉伸变形。"""
        self._update_columns(self.width())
        self._resize_separators()
        super().resizeEvent(event)

    def eventFilter(self, watched, event):
        """滚动视口变化时锁定内容宽度，防止滚动条覆盖最后一列。"""
        if watched is self._scroll_viewport and event.type() == QEvent.Resize:
            self.setFixedWidth(max(1, watched.width()))
            self._update_columns(watched.width())
            self._resize_separators()
        return super().eventFilter(watched, event)

    def dragEnterEvent(self, event):
        """接受内部项目拖拽和资源管理器提供的本地文件 URL。"""
        if self._is_internal_drag(event) or (self._allow_external_drop and event.mimeData().hasUrls()):
            self._show_drop_target(event.position().toPoint())
            event.acceptProposedAction()
            return
        event.ignore()

    def dragMoveEvent(self, event):
        """移动拖拽时更新目标卡片高亮。"""
        if self._is_internal_drag(event) or (self._allow_external_drop and event.mimeData().hasUrls()):
            self._show_drop_target(event.position().toPoint())
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event):
        """拖出网格后取消高亮。"""
        self._drop_target.hide()
        event.accept()

    def dropEvent(self, event):
        """将内部拖拽转换为合组或排序请求；外部 URL 交给业务页新增。"""
        self._drop_target.hide()
        target = self._tile_at(event.position().toPoint())
        target_id = target.node["id"] if target else ""
        if self._is_internal_drag(event):
            source_id = bytes(event.mimeData().data("application/x-winbox-shortcut-file-id")).decode("utf-8")
            if source_id and source_id != target_id:
                if target and target.node["kind"] == "item":
                    self.merge_requested.emit(source_id, target_id)
                elif target and target.node["kind"] == "group":
                    self.move_requested.emit(source_id, target_id)
                else:
                    self.move_requested.emit(source_id, "")
            event.acceptProposedAction()
            return
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile() and Path(url.toLocalFile()).exists()]
        if paths:
            self.external_paths_dropped.emit(paths, target_id)
            event.acceptProposedAction()
            return
        event.ignore()

    def _is_internal_drag(self, event):
        return event.mimeData().hasFormat("application/x-winbox-shortcut-file-id")

    def _update_columns(self, width):
        scale = UiScaleManager.for_widget(self)
        columns = max(1, (max(1, width) + scale.px(8)) // (scale.px(self._tile_metrics["width"]) + scale.px(8)))
        if columns != self._columns:
            self._columns = columns
            self._refresh()

    def refresh_scale(self):
        """切档后同步网格间距和列数；尺寸改变不修改节点清单。"""
        scale = UiScaleManager.for_widget(self)
        self._layout.setSpacing(scale.px(8))
        self._layout.setContentsMargins(0, 0, 0, scale.px(12))
        self._update_columns(self.width())
        for tile in self.findChildren(GroupedLauncherTile):
            tile.refresh_scale()
        for separator in self.findChildren(GroupedLauncherSeparator):
            separator.setMinimumHeight(scale.px(30))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange) and hasattr(self, "_layout"):
            self.refresh_scale()

    def _refresh(self):
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget:
                # deleteLater 会让旧卡片继续可见到下一轮事件循环；窗口 resize 触发连续刷新时，
                # 新旧卡片会在同一坐标短暂叠在一起。先隐藏并脱离父控件再延迟释放。
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        row = 0
        column = 0
        for node in self._nodes:
            if node["kind"] == "separator":
                if column:
                    row += 1
                    column = 0
                separator = GroupedLauncherSeparator(node.get("name", ""), self)
                # 网格列固定为图标宽度，跨列不会自然撑满视口；分隔符必须显式占满容器宽度。
                separator.setFixedWidth(max(1, self.width()))
                self._layout.addWidget(separator, row, 0, 1, self._columns)
                row += 1
                continue
            tile_node = dict(node)
            tile_node.setdefault("metrics", self._tile_metrics)
            tile = GroupedLauncherTile(tile_node, self)
            tile.clicked.connect(self._on_tile_clicked)
            tile.double_clicked.connect(self._on_tile_double_clicked)
            tile.context_requested.connect(self._on_tile_context_requested)
            self._layout.addWidget(tile, row, column)
            column += 1
            if column >= self._columns:
                row += 1
                column = 0

    def _on_tile_clicked(self, kind, node_id):
        if kind == "item":
            self.item_clicked.emit(node_id)
        elif self._open_group_on_click:
            self.group_opened.emit(node_id)

    def _on_tile_double_clicked(self, kind, node_id):
        if kind == "group":
            self.group_opened.emit(node_id)
        else:
            self.item_double_clicked.emit(node_id)

    def _on_tile_context_requested(self, kind, node_id, global_pos):
        if kind == "group":
            self.group_context_requested.emit(node_id, global_pos)
        else:
            self.item_context_requested.emit(node_id, global_pos)

    def _tile_at(self, position):
        for tile in self.findChildren(GroupedLauncherTile):
            if tile.geometry().contains(position):
                return tile
        return None

    def tile_for_id(self, node_id):
        """返回当前网格中指定节点的卡片，供覆盖面板定位收回动画。"""
        return next(
            (tile for tile in self.findChildren(GroupedLauncherTile) if tile.node.get("id") == node_id),
            None,
        )

    def _show_drop_target(self, position):
        tile = self._tile_at(position)
        if tile is None:
            self._drop_target.hide()
            return
        self._drop_target.setGeometry(tile.geometry())
        self._drop_target.show()
        self._drop_target.raise_()

    def _resize_separators(self):
        """视口改变但列数未变时，同步整行分隔符的真实宽度。"""
        for separator in self.findChildren(GroupedLauncherSeparator):
            separator.setFixedWidth(max(1, self.width()))
