from PySide6.QtCore import QSize
from PySide6.QtWidgets import QProgressBar, QHBoxLayout, QWidget, QSizePolicy, QLabel


class StatusProgressBar(QProgressBar):
    def __init__(self, parent=None):
        super(StatusProgressBar, self).__init__(parent)
        self.setStyleSheet("font-size: 10pt;")
        # self.setMinimumWidth(300)
        # self.setMaximumWidth(300)


class LabelProgressBarHeader(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.hlayout = QHBoxLayout(self)
        self.hlayout.setContentsMargins(0, 0, 0, 0)
        self.hlayout.setSpacing(0)
        self._icon_label = None
        self._text_label = None
        self.progress_bar = StatusProgressBar(self)
        self.hlayout.addWidget(self.progress_bar)
        # self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)

    def set_icon(self, icon):
        if self._icon_label and icon is None:
            self.hlayout.removeItem(self.hlayout.itemAt(0))
        if icon:
            if self._icon_label is None:
                self._icon_label = QLabel(self)
            self._icon_label.setPixmap(icon.pixmap(QSize(16, 16)))
            self._icon_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            self._icon_label.setFixedSize(16, 16)

            self.hlayout.insertWidget(0, self._icon_label)

    def set_text(self, text):
        index = 1 if self._icon_label else 0
        if self._text_label and text is None:
            self.hlayout.removeItem(self.hlayout.itemAt(index))
        if text:
            if self._text_label is None:
                self._text_label = QLabel(self)
            self._text_label.setText(text)
            self._text_label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
            self.hlayout.insertWidget(index, self._text_label)

    def set_value(self, value):
        self.progress_bar.setValue(value)

    def set_format(self, format_):
        self.progress_bar.setFormat(format_)

    def set_range(self, min_value, max_value):
        self.progress_bar.setRange(min_value, max_value)

    def set_minimum(self, value):
        self.progress_bar.setMinimum(value)

    def set_maximum(self, value):
        self.progress_bar.setMaximum(value)

    def value(self):
        return self.progress_bar.value()
