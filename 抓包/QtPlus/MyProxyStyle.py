from PySide6.QtWidgets import (QWidget, QProxyStyle, QStyle, QStyleOption)


class MenuStyleProxy(QProxyStyle):

    def pixelMetric(self, metric: QStyle.PixelMetric, option: QStyleOption, widget: QWidget) -> int:
        if metric == QStyle.PM_SmallIconSize:
            return 26
        else:
            return QProxyStyle.pixelMetric(self, metric, option, widget)
