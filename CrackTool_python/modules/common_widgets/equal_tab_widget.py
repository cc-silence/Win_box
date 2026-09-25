"""按最长标签内容统一宽度的横向标签栏，字体缩放时自动重新计算。"""
from PySide6.QtWidgets import QTabBar, QTabWidget


class EqualTabBar(QTabBar):
    """所有标签以相同内容宽度参与 Qt 布局，文字保持原生居中绘制。"""

    def tabSizeHint(self, index):
        size = super().tabSizeHint(index)
        if self.count():
            size.setWidth(max(super(EqualTabBar, self).tabSizeHint(i).width()
                              for i in range(self.count())))
        return size


class EqualTabWidget(QTabWidget):
    """仅横向主导航使用；嵌套字典预设标签不受影响。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        bar = EqualTabBar(self)
        bar.setDrawBase(False)
        bar.setExpanding(False)
        bar.setUsesScrollButtons(True)
        self.setTabBar(bar)
