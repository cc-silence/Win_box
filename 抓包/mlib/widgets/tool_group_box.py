import typing

from PySide6.QtGui import Qt
from PySide6.QtWidgets import QGridLayout, QWidget, QSizePolicy, QSpacerItem, QScrollArea, QGroupBox


class ToolGroupBox(QGroupBox):
    @typing.overload
    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal, parent: QWidget = None):
        pass

    @typing.overload
    def __init__(self, parent: QWidget = None):
        pass

    def __init__(self, orientation=Qt.Orientation.Horizontal, parent=None):
        if parent is None and isinstance(orientation, QWidget):
            parent, orientation = orientation, Qt.Orientation.Horizontal
        super().__init__(parent)
        self._grid = QGridLayout(self)
        self._orientation = orientation
        self._grid.setContentsMargins(0, 9, 0, 0)
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Expanding)

    def add_widget(self, widget, row=None, col=None):
        row, col = self._index(row, col)
        self._grid.addWidget(widget, row, col, 1, 1)
        return widget

    def add_item(self, item, row=None, col=None):
        row, col = self._index(row, col)
        self._grid.addItem(item, row, col, 1, 1)

    def add_layout(self, layout, row=None, col=None):
        row, col = self._index(row, col)
        self._grid.addLayout(layout, row, col, 1, 1)

    def _index(self, row, col):
        if row is None:
            if self._orientation == Qt.Orientation.Horizontal:
                row = 0
            else:
                row = self._grid.rowCount()
        if col is None:
            if self._orientation == Qt.Orientation.Horizontal:
                col = self._grid.columnCount()
            else:
                col = 0
        return row, col

    def widgets(self, exclude_widgets=None):
        result = []
        if exclude_widgets is None:
            exclude_widgets = []
        elif not isinstance(exclude_widgets, (tuple, list)):
            exclude_widgets = [exclude_widgets]
        for child in self.children():
            if isinstance(child, QWidget):
                if child in exclude_widgets:
                    continue
                result.append(child)
        return result


class ToolGroupBoxBar(QScrollArea):

    @typing.overload
    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal, parent: QWidget = None):
        pass

    @typing.overload
    def __init__(self, parent: QWidget = None):
        pass

    def __init__(self, orientation=Qt.Orientation.Horizontal, parent=None):

        if parent is None and isinstance(orientation, QWidget):
            parent, orientation = orientation, Qt.Orientation.Horizontal
        super().__init__(parent)
        self.setWidgetResizable(True)
        self._widget = QWidget()
        self._widget.setFixedWidth(self.width()*2)
        self._grid_private = QGridLayout(self._widget)
        self._grid = QGridLayout()
        self._grid_private.addLayout(self._grid, 0, 0, 1, 1)
        self._grid_private.addItem(QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Preferred), 0, 1, 1, 1)
        self._grid_private.addItem(QSpacerItem(0, 0, QSizePolicy.Preferred, QSizePolicy.Expanding), 1, 0, 1, 1)
        self._orientation = orientation
        self.setWidget(self._widget)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid_private.setContentsMargins(0, 0, 0, 0)
        if orientation == Qt.Orientation.Horizontal:
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        else:
            self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Expanding)

    def add_widget(self, widget, row=None, col=None):
        row, col = self._index(row, col)
        self._grid.addWidget(widget, row, col, 1, 1)
        return widget

    def add_setting_button(self, button, row=None, col=None):
        row, col = self._index(row, col)


    def add_item(self, item, row=None, col=None):
        row, col = self._index(row, col)
        self._grid.addItem(item, row, col, 1, 1)

    def add_layout(self, layout, row=None, col=None):
        row, col = self._index(row, col)
        self._grid.addLayout(layout, row, col, 1, 1)

    def _index(self, row, col):
        if row is None:
            if self._orientation == Qt.Orientation.Horizontal:
                row = 0
            else:
                row = self._grid.rowCount()
        if col is None:
            if self._orientation == Qt.Orientation.Horizontal:
                col = self._grid.columnCount()
            else:
                col = 0
        return row, col


    def widgets(self, widgets=None):
        """
        :param widgets: 从结果中配出指定的一组widget
        :return:
        """
        if widgets is None:
            widgets = []
        elif not isinstance(widgets,(tuple,list)):
            widgets = [widgets]

        result = [child for child in self.widget().children() if isinstance(child, QWidget) and child not in widgets]
        return result