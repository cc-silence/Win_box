"""带眼睛开关的表头；只管画眼睛和点眼睛，不碰排序逻辑。"""

from PySide6.QtCore import Qt, QRect, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHeaderView

EYE_SIZE = 18
EYE_MARGIN = 6

# 眼睛描线色必须由表格按主题下发；嗅探残留画笔在深色底下会画出黑色对黑色。
EYE_COLOR_DARK = "#c3ccd8"
EYE_COLOR_LIGHT = "#3d4b5e"


def eye_rect(section_rect):
    """返回表头格内右侧居中的眼睛矩形；点击只认这一块。"""
    left = section_rect.right() - EYE_MARGIN - EYE_SIZE + 1
    top = section_rect.top() + max(0, (section_rect.height() - EYE_SIZE) // 2)
    return QRect(left, top, EYE_SIZE, EYE_SIZE)


class PrivacyHeaderView(QHeaderView):
    """在指定列画眼睛开关；点中眼睛只发信号，不触发排序。"""

    eyeClicked = Signal(int)

    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self._eye_sections = set()
        self._masked = {}
        self._pressed_section = -1
        self._eye_color = QColor(EYE_COLOR_DARK)

    def set_eye_color(self, color):
        """设置眼睛描线色；表格在主题切换时下发。"""
        self._eye_color = QColor(color)
        self.viewport().update()

    def set_eye_sections(self, sections):
        """设置哪些逻辑列显示眼睛；其他列与原生表头一致。"""
        self._eye_sections = set(sections)
        self.viewport().update()

    def set_masked(self, section, masked):
        """更新睁眼/闭眼状态并重画该节。"""
        self._masked[section] = bool(masked)
        self.viewport().update()

    def is_masked(self, section):
        """返回该列当前是否隐藏。"""
        return bool(self._masked.get(section))

    def paintSection(self, painter, rect, logicalIndex):
        """先画原生表头，再在右侧补眼睛。"""
        super().paintSection(painter, rect, logicalIndex)
        if logicalIndex not in self._eye_sections:
            return
        eye = eye_rect(rect)
        color = QColor(self._eye_color)
        if not color.isValid():
            color = QColor("#8a93a0")
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        pen = painter.pen()
        pen.setColor(color)
        pen.setWidth(2)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        center = eye.center()
        radius_x = (eye.width() - 4) // 2
        radius_y = (eye.height() - 4) // 2
        painter.drawEllipse(center, radius_x, radius_y)
        if self._masked.get(logicalIndex):
            painter.drawLine(eye.topLeft(), eye.bottomRight())
        else:
            painter.setBrush(color)
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(center, 3, 3)
        painter.restore()

    def mousePressEvent(self, event):
        """点中眼睛只记录，不交给基类（避免误触排序）。"""
        section = self.logicalIndexAt(event.pos())
        if section in self._eye_sections and eye_rect(self._section_rect(section)).contains(event.pos()):
            self._pressed_section = section
            event.accept()
            return
        self._pressed_section = -1
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        """在同一只眼睛内松开才发信号，否则走默认行为。"""
        section = self._pressed_section
        self._pressed_section = -1
        if section in self._eye_sections and eye_rect(self._section_rect(section)).contains(event.pos()):
            self.eyeClicked.emit(section)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _section_rect(self, section):
        """按视口坐标重建该节矩形；隐藏列返回空矩形。"""
        if section < 0 or self.isSectionHidden(section):
            return QRect()
        left = self.sectionViewportPosition(section)
        return QRect(left, 0, self.sectionSize(section), self.height())
