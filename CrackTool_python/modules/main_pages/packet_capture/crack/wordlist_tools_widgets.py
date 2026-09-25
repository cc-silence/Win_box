"""字典工具的紧凑选项：保留原生复选框样式，按可用宽度切换一行或两行。"""

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QCheckBox, QSizePolicy, QStyle, QStyleOptionButton


class CompareDedupCheckBox(QCheckBox):
    """在目标按钮行右侧换行，尺寸由当前字体及主题决定，不使用定时测量。"""

    _single = "同时进行内部核对去重"
    _wrapped = "同时进行\n内部核对去重"
    preferredHeightChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(self._single, parent)
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setAccessibleName(self._single)

    def _text_size(self, text):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = text
        content = self.fontMetrics().size(Qt.TextShowMnemonic, text)
        return self.style().sizeFromContents(QStyle.CT_CheckBox, option, content, self)

    def sizeHint(self):
        return self._text_size(self._single)

    def minimumSizeHint(self):
        size = self._text_size(self._wrapped)
        size.setHeight(self.sizeHint().height())
        return size

    def heightForWidth(self, width):
        return self._text_size(self._single if width >= self.sizeHint().width() else self._wrapped).height()

    def _fit_text(self):
        text = self._single if self.width() >= self.sizeHint().width() else self._wrapped
        if text != self.text():
            self.setText(text)
        self.preferredHeightChanged.emit(self.heightForWidth(self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._fit_text()
            self.updateGeometry()
