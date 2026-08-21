from PySide6.QtWidgets import (QMenu, QGraphicsDropShadowEffect)
from PySide6.QtGui import (QColor, QAction)
from PySide6.QtCore import (Qt, )


class Menu(QMenu):
    """带有阴影的菜单"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.shadow = QGraphicsDropShadowEffect(self)
        self.shadow.setOffset(0, 1)
        self.shadow.setColor(QColor(0, 0, 0, 150))
        self.shadow.setBlurRadius(12)
        self.setGraphicsEffect(self.shadow)

        self.icon = None

