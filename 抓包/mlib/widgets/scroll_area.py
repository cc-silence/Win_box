from PySide6.QtWidgets import QFrame, QWidget, QScrollArea


class ScrollArea(QScrollArea):
    """滚动区域"""

    def __init__(self, parent=None):
        super(ScrollArea, self).__init__(parent)
        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(True)

        self._contents_widget = QWidget(self)
        self.setWidget(self._contents_widget)
        # self.setLayout(self.widget_layout)

    @property
    def contents_widget(self):
        """返回中心widget控件"""
        return self._contents_widget
