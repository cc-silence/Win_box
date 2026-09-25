from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QPushButton


class ToggleSwitch(QPushButton):
    """自定义滑动开关按钮，使用 QPainter 绘制轨道和拨纽，带滑动 + 颜色渐变动画。

    主要作用：提供可复用的滑动开关控件，支持亮色/暗色主题和动画。
    输入参数：parent 为父控件。
    返回值：无。
    副作用：无。
    限制：水平滑动开关，全部绘制尺寸随控件实际大小同比例变化。
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(40, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setFlat(True)
        self._light_theme = False
        self._knob_progress = 0.0
        # 手动动画计时器（比 QPropertyAnimation 更可控）
        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._anim_tick)
        self._anim_start = 0.0
        self._anim_target = 0.0
        self._anim_elapsed = 0

    def set_light_theme(self, is_light):
        self._light_theme = is_light
        self.update()

    def sync_knob(self):
        """初始化或外部 setChecked 后，让拨纽立即对齐到当前开关状态。"""
        self._knob_progress = 1.0 if self.isChecked() else 0.0
        self.update()

    def mouseReleaseEvent(self, event):
        """点击后先走父类切换状态，再驱动拨纽和轨道渐变动画。"""
        super().mouseReleaseEvent(event)
        target = 1.0 if self.isChecked() else 0.0
        self._start_anim(target)

    def _start_anim(self, target):
        self._anim_start = self._knob_progress
        self._anim_target = target
        self._anim_elapsed = 0
        self._anim_timer.start(16)  # ~60fps

    def _anim_tick(self):
        self._anim_elapsed += 16
        t = min(self._anim_elapsed / 120.0, 1.0)
        # OutQuad: t*(2-t)（快速起步，平滑结束，比 Cubic 更干脆）
        eased = t * (2 - t)
        self._knob_progress = self._anim_start + (self._anim_target - self._anim_start) * eased
        self.update()
        if t >= 1.0:
            self._anim_timer.stop()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        # 统一在 40×22 逻辑画布绘制，轨道、边框、拨纽和移动距离同时缩放。
        painter.scale(self.width() / 40.0, self.height() / 22.0)
        rect = QRectF(0, 0, 40, 22)
        p = self._knob_progress  # 0→1 动画进度

        # 定义开/关的轨道颜色
        if self._light_theme:
            off_track = QColor("#c96a78")
            off_track.setAlpha(205)
            off_border = QColor("#d9828d")
            off_border.setAlpha(215)
            on_track = QColor("#0078d4")
            on_track.setAlpha(215)
            on_border = QColor("#2d8fd8")
            on_border.setAlpha(225)
        else:
            off_track = QColor("#9a4d5f")
            off_track.setAlpha(165)
            off_border = QColor("#b36a78")
            off_border.setAlpha(185)
            on_track = QColor("#0078d4")
            on_track.setAlpha(190)
            on_border = QColor("#2d8fd8")
            on_border.setAlpha(210)

        # 根据进度插值颜色
        def lerp(a, b, t):
            return QColor(
                int(a.red() + (b.red() - a.red()) * t),
                int(a.green() + (b.green() - a.green()) * t),
                int(a.blue() + (b.blue() - a.blue()) * t),
                int(a.alpha() + (b.alpha() - a.alpha()) * t),
            )

        painter.setPen(lerp(off_border, on_border, p))
        painter.setBrush(lerp(off_track, on_track, p))
        painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 10, 10)

        # 拨纽位置随进度滑动
        knob_size = 16
        knob_margin = 3
        knob_x = knob_margin + (rect.width() - knob_size - 2 * knob_margin) * p
        knob_y = (rect.height() - knob_size) // 2

        knob_color = QColor("#333" if self._light_theme else "#eee")
        painter.setPen(Qt.NoPen)
        painter.setBrush(knob_color)
        painter.drawEllipse(QRectF(knob_x, knob_y, knob_size, knob_size))

    def sizeHint(self):
        return QSize(40, 22)
