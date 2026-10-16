"""公共下拉框：统一弹出列表绘制，不改变单选或调用方的多选语义。"""

from contextlib import contextmanager
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QComboBox, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from modules.dialog_theme import combo_popup_stylesheet, detect_light_theme
from modules.ui_scale_manager import UiScaleManager


@contextmanager
def popup_theme_transaction():
    """主窗口更换 QSS 期间不判断中间主题，由调用方统一刷新最终弹出样式。"""
    app=QApplication.instance()
    previous=getattr(app,"_winbox_popup_theme_depth",0)
    app._winbox_popup_theme_depth=previous+1
    try:yield
    finally:app._winbox_popup_theme_depth=previous


class ComboPopupDelegate(QStyledItemDelegate):
    """让 Qt 6.3 的弹出视图也按公共 QSS 绘制复选框；普通项目仍走原生绘制。"""

    def sizeHint(self, option, index):
        """补齐原生组合框代理的焦点留白，单选和多选使用相同的行高。"""
        size = super().sizeHint(option, index)
        view = self.parent()
        size.setHeight(size.height() + 2 * view.style().pixelMetric(
            QStyle.PM_FocusFrameVMargin, option, view))
        return size

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        if not opt.features & QStyleOptionViewItem.HasCheckIndicator:
            super().paint(painter, option, index)
            return
        view = opt.widget or self.parent()
        opt.widget = view
        style = view.style()
        rect = style.subElementRect(QStyle.SE_ItemViewItemCheckIndicator, opt, view)
        # 不能先调用 super().paint() 再遮盖：QSS 内边距会移动原生 indicator，
        # 造成裁剪区外残留方框。去掉原生勾选特征，公共 indicator 只绘制一次。
        background = QStyleOptionViewItem(opt)
        background.features &= ~(QStyleOptionViewItem.HasCheckIndicator |
                                 QStyleOptionViewItem.HasDisplay | QStyleOptionViewItem.HasDecoration)
        background.text = ""
        background.icon = QIcon()
        painter.save()
        try:
            painter.setClipRect(opt.rect, Qt.IntersectClip)
            style.drawControl(QStyle.CE_ItemViewItem, background, painter, view)
            content = QStyleOptionViewItem(opt)
            content.features &= ~QStyleOptionViewItem.HasCheckIndicator
            spacing = style.pixelMetric(QStyle.PM_CheckBoxLabelSpacing, opt, view)
            if opt.direction == Qt.RightToLeft:
                content.rect.setRight(rect.left() - spacing)
            else:
                content.rect.setLeft(rect.right() + spacing)
            style.drawControl(QStyle.CE_ItemViewItem, content, painter, view)
            opt.rect = rect
            opt.state &= ~(QStyle.State_On | QStyle.State_Off | QStyle.State_NoChange)
            opt.state |= (QStyle.State_On if opt.checkState == Qt.Checked else
                          QStyle.State_NoChange if opt.checkState == Qt.PartiallyChecked else QStyle.State_Off)
            painter.setClipRect(rect, Qt.IntersectClip)
            style.drawPrimitive(QStyle.PE_IndicatorItemViewItemCheck, opt, painter, view)
        finally:
            painter.restore()


class CommonComboBox(QComboBox):
    """可直接替换 QComboBox；弹出视图共用主题，选择信号和业务数据保持原生。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._configure_popup()

    def _configure_popup(self):
        """初建或替换视图后接回公共代理和主题，不丢失自定义弹出宽度策略。"""
        self.view().setProperty("winboxComboPopup", True)
        self.view().setItemDelegate(ComboPopupDelegate(self.view()))
        self.set_light_theme(detect_light_theme(self, getattr(self, "_popup_light", False)))

    def setView(self, view):
        super().setView(view)
        self._configure_popup()

    def set_light_theme(self, light):
        """显式刷新独立弹出窗口，不复制调用页面的整套样式。"""
        self._popup_light = bool(light)
        scale=UiScaleManager.for_widget(self)
        key=(bool(light),scale.global_scale,scale._resolved_font())
        if getattr(self,"_popup_scale_key",None)==key:
            stylesheet=self._popup_stylesheet
        else:
            stylesheet=scale.scale_stylesheet(combo_popup_stylesheet(light))
            self._popup_scale_key=key
            self._popup_stylesheet=stylesheet
        if self.view().styleSheet() != stylesheet:
            self.view().setStyleSheet(stylesheet)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.StyleChange, QEvent.PaletteChange) and not getattr(QApplication.instance(),"_winbox_popup_theme_depth",0):
            self.set_light_theme(detect_light_theme(self, getattr(self, "_popup_light", False)))
