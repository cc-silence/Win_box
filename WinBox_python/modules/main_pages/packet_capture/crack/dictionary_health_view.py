"""来源健康颜色和启动确认；颜色取自主题语义调色板，保留正常图标。"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QLabel, QStyledItemDelegate


class DictionaryHealthDelegate(QStyledItemDelegate):
    """每次绘制读取当前主题颜色，不缓存颜色或替换文件图标。"""

    def __init__(self, view):
        super().__init__(view)
        self.semantic = QLabel(view)
        self.semantic.setObjectName("dictionaryUnavailableColor")
        self.semantic.hide()

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.data(Qt.UserRole + 4):
            self.semantic.ensurePolished()
            color = self.semantic.palette().color(QPalette.WindowText)
            option.palette.setColor(QPalette.Text, color)
            option.palette.setColor(QPalette.HighlightedText, color)
