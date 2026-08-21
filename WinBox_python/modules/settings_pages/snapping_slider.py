from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSlider


class SnappingSlider(QSlider):
    # 拖拽时吸附到 singleStep 倍数的自定义滑杆。
    # 点击轨道和键盘左右键按步进移动时不影响，仅仅拖拽时自动吸附到最近的 step 值。
    # 因为 round(x / step) * step 在 step=10 和 range 80-150 时刚好交错排列，
    # 不会出现某个刻度上跳下跳的情况。

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._dragging = False

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._dragging = False
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            if self.orientation() == Qt.Horizontal:
                # 把鼠标所在像素位置换算成滑杆的值
                raw = QSlider.minimum(self) + (QSlider.maximum(self) - QSlider.minimum(self)) * event.position().x() / max(1, self.width())
                raw = max(self.minimum(), min(self.maximum(), raw))
                step = self.singleStep()
                snapped = round(raw / step) * step
                snapped = max(self.minimum(), min(self.maximum(), snapped))
                if snapped != self.value():
                    self.setValue(snapped)
                return
        super().mouseMoveEvent(event)
