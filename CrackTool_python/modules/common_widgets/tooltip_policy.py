"""WinBox 统一鼠标提示策略。

控件只保存原始提示文字；应用级事件过滤器在显示时统一生成富文本，
避免纯文本和各窗口手写 HTML 使用不同的内部边距。
"""

from html import escape

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QFont, QGuiApplication, QTextLayout, QTextOption
from PySide6.QtWidgets import QAbstractItemView, QToolTip, QWidget
from modules.ui_scale_manager import UiScaleManager

TOOLTIP_TEXT_WIDTH = 360
# padding 写死在 HTML 里，不依赖 QSS，确保每次显示边距一致。
# QSS 的 QToolTip padding 已设为 0，避免双重叠加。
_TOOLTIP_BODY_STYLE = "margin: 0; padding: 8px 12px;"


def format_tooltip_text(text: str, max_width=TOOLTIP_TEXT_WIDTH, font=None) -> str:
    """Wrap by measured glyph width, including long paths; retain original widget text."""
    font = QFont(font or QToolTip.font())
    width = max(1, int(max_width))
    lines = []
    for paragraph in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not paragraph:
            lines.append("")
            continue
        layout = QTextLayout(paragraph, font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        # Qt line offsets count UTF-16 units, not Python Unicode code points.
        utf16 = paragraph.encode("utf-16-le", errors="surrogatepass")
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            start, end = line.textStart(), line.textStart() + line.textLength()
            lines.append(utf16[2 * start:2 * end].decode("utf-16-le", errors="surrogatepass"))
        layout.endLayout()
    content = "<br>".join(escape(line) for line in lines)
    family = escape(font.family(), quote=True)
    size = f"font-size: {font.pointSizeF()}pt;" if font.pointSizeF() > 0 else f"font-size: {font.pixelSize()}px;"
    return (f'<html><body style="{_TOOLTIP_BODY_STYLE}">'
            f'<p style="margin: 0; white-space: pre; font-family: &quot;{family}&quot;; {size}">'
            f'{content}</p></body></html>')


class TooltipPolicyFilter(QObject):
    """在 Tooltip 显示前统一文本布局的应用级事件过滤器。

    过滤器只处理 QWidget 的 QEvent.ToolTip，不修改控件保存的原始 tooltip。
    因此业务模块仍按 Qt 原生方式调用 setToolTip()，长短提示都使用相同的外层 QSS 边距。
    """

    def eventFilter(self, watched, event):
        """拦截 tooltip 事件并显示标准化内容。

        参数：watched 是接收事件的 Qt 对象，event 是当前 Qt 事件。
        返回值：处理 tooltip 时返回 True 阻止 Qt 的默认显示，其余事件交给父类。
        副作用：可能显示或隐藏全局 QToolTip，不修改业务控件的状态和配置。
        """
        # QApplication 事件过滤器也会收到 QSpacerItem 等非 QObject 对象；PySide 的基类
        # eventFilter 不能接收它们，直接返回 False 交回 Qt 即可。
        if not isinstance(watched, QObject):
            return False
        if event.type() != QEvent.ToolTip or not isinstance(watched, QWidget):
            return super().eventFilter(watched, event)
        text = self._item_view_tooltip(watched, event) or watched.toolTip()
        if text:
            scale = UiScaleManager.for_widget(watched)
            screen = QGuiApplication.screenAt(event.globalPos()) or watched.screen()
            width = min(scale.px(TOOLTIP_TEXT_WIDTH), screen.availableGeometry().width() - scale.px(40))
            font = QFont(scale._resolved_font())
            font.setPointSizeF(scale.font_pt(1))
            QToolTip.showText(event.globalPos(), format_tooltip_text(text, width, font), watched)
        else:
            QToolTip.hideText()
            event.ignore()
        return True

    @staticmethod
    def _item_view_tooltip(watched, event):
        """返回鼠标所在表格/列表单元格的 TooltipRole 文本。

        参数：watched 是接收 Tooltip 事件的控件；event 提供相对鼠标位置。
        返回值：当前索引的提示文本；鼠标不在项目视图单元格时返回空字符串。
        副作用：无，只读取模型数据。
        调用限制：QTableWidget 的 Tooltip 事件通常由 viewport 接收，不能只读取
        watched.toolTip()，否则 QTableWidgetItem.setToolTip() 写入的备注会被全局策略吞掉。
        """
        view = None
        viewport_pos = event.pos()
        if isinstance(watched, QAbstractItemView):
            view = watched
            viewport_pos = view.viewport().mapFrom(watched, event.pos())
        else:
            parent = watched.parentWidget()
            if isinstance(parent, QAbstractItemView) and watched is parent.viewport():
                view = parent
        if view is None:
            return ""
        index = view.indexAt(viewport_pos)
        if not index.isValid():
            return ""
        return str(index.data(Qt.ToolTipRole) or "")


def install_tooltip_policy(app) -> TooltipPolicyFilter | None:
    """为 QApplication 安装一次全局 Tooltip 统一策略。

    参数：app 是当前 QApplication 实例；传入 None 时不执行。
    返回值：已安装的 TooltipPolicyFilter，方便调用方长期持有或测试。
    副作用：向 QApplication 注册事件过滤器，但同一应用实例只会注册一次。
    """
    if app is None:
        return None
    existing = getattr(app, "_winbox_tooltip_policy", None)
    if existing is not None:
        return existing
    policy = TooltipPolicyFilter(app)
    app.installEventFilter(policy)
    app._winbox_tooltip_policy = policy
    return policy
