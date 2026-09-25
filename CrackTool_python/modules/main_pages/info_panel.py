"""共享信息面板组件。

为 SoftwareDownloadPage 和 SoftwareUpdatePage 提供统一的信息展示面板，
包含只读 QPlainTextEdit 和文字缩放控件。

主要作用：消除下载页和更新页之间信息面板的重复布局和样式代码。
"""

from PySide6.QtCore import Qt, QSize, QTimer, QSignalBlocker
from PySide6.QtGui import QAction, QColor, QFont, QTextCharFormat, QTextCursor, QPalette
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QPlainTextEdit,
    QToolButton,
    QVBoxLayout,
)

from collections import deque
from modules.display_privacy import controller_for
from modules.dialog_theme import create_themed_menu
from modules.ui_scale_manager import UiScaleManager
from modules.icon_utils import get_theme_icon, get_visibility_icon
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar


class InfoPanel(QFrame):
    """共享信息面板，包含只读文本框 + 文字缩放按钮。

    主要作用：统一下载页和更新页的右侧信息面板布局与行为。
    调用方式：页面在 _build_ui() 中创建实例，添加到右侧布局。
    参数：
        parent: 父控件
        placeholder_text: 信息框占位文本
        default_text: 信息框初始文本
        zoom_out_tooltip: 缩小按钮的 tooltip
        zoom_in_tooltip: 放大按钮的 tooltip
        light_theme: 初始亮色主题状态
        scale_manager: 缩放管理器（可选）
    """

    def __init__(self, parent=None, placeholder_text="", default_text="",
                 zoom_out_tooltip="缩小文字", zoom_in_tooltip="放大文字",
                 light_theme=False, scale_manager=None,
                 initial_font_delta=0, save_font_delta_callback=None,
                 floating_zoom_controls=False, color_success_messages=False):
        super().__init__(parent)
        self.setObjectName("downloadInfoPanel")
        self._light_theme = light_theme
        self._scale_manager = scale_manager
        self._save_font_delta_callback = save_font_delta_callback
        self._info_font_delta = initial_font_delta
        self._floating_zoom_controls = bool(floating_zoom_controls)
        self._color_success_messages = bool(color_success_messages)
        self._content_hidden = False
        self._privacy = controller_for(self)
        self._entries = deque(((line, "info") for line in str(default_text).split("\n")), maxlen=2000)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 只读信息文本框，所有 append_info 写入的内容都会显示在这里
        self.info_box = QPlainTextEdit(self)
        self.info_box.setObjectName("downloadInfoBox")
        self.info_box.setAttribute(Qt.WA_StyledBackground, True)
        self.info_box.setReadOnly(True)
        self._info_interaction_flags = self.info_box.textInteractionFlags()
        self.info_box.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self.info_box, inset_track=True))
        # 抓包信息按窗口宽度自动换行，横向滚动条没有实际用途，因此不创建也不预留槽位。
        # 下载和更新页继续使用原有横向自动隐藏滚动条，避免改变既有日志布局。
        if self._floating_zoom_controls:
            self.info_box.setLineWrapMode(QPlainTextEdit.WidgetWidth)
            self.info_box.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        else:
            self.info_box.setHorizontalScrollBar(AutoHideScrollBar(Qt.Horizontal, self.info_box))
        self.info_box.setProperty("floatingZoomControls", self._floating_zoom_controls)
        self.info_box.setPlaceholderText(placeholder_text)
        self.info_box.setPlainText(self._privacy.text(default_text) if self._privacy else default_text)
        layout.addWidget(self.info_box, 1)

        # 抓包页可使用悬浮小面板，避免底部整行工具栏压缩信息文本；下载和更新页
        # 默认继续使用原来的底部工具行，保持既有界面不变。
        # 悬浮控件直接挂在信息框本体，而不是 viewport。QPlainTextEdit 的 viewport 会因
        # 8px 文本内边距向内收缩，挂在 viewport 上会在控件下方留下明显空隙。
        zoom_parent = self.info_box if self._floating_zoom_controls else self

        self.zoom_out_btn = _create_zoom_button(
            zoom_parent, ":/icons/images/icons/cil-zoom-out.png", zoom_out_tooltip,
            self._light_theme,
        )
        self.zoom_in_btn = _create_zoom_button(
            zoom_parent, ":/icons/images/icons/cil-zoom-in.png", zoom_in_tooltip,
            self._light_theme,
        )
        self.visibility_btn = None

        if self._floating_zoom_controls:
            self.zoom_overlay = QFrame(self.info_box)
            self.zoom_overlay.setObjectName("downloadInfoZoomOverlay")
            self.zoom_overlay.setAttribute(Qt.WA_StyledBackground, True)
            self.zoom_out_btn.setParent(self.zoom_overlay)
            self.zoom_in_btn.setParent(self.zoom_overlay)
            zoom_row = QHBoxLayout(self.zoom_overlay)
            zoom_row.setContentsMargins(3, 1, 3, 1)
            zoom_row.setSpacing(1)
            self.zoom_out_btn.setFixedSize(26, 26)
            self.zoom_in_btn.setFixedSize(26, 26)
            self.zoom_out_btn.setObjectName("downloadInfoZoomButton")
            self.zoom_in_btn.setObjectName("downloadInfoZoomButton")
            self.zoom_out_btn.setIconSize(QSize(15, 15))
            self.zoom_in_btn.setIconSize(QSize(15, 15))
            zoom_row.addWidget(self.zoom_out_btn)
            zoom_row.addWidget(self.zoom_in_btn)
            self.visibility_btn = QToolButton(self.zoom_overlay)
            self.visibility_btn.setObjectName("downloadInfoZoomButton")
            self.visibility_btn.setFixedSize(26, 26)
            self.visibility_btn.setIconSize(QSize(18, 18))
            self.visibility_btn.setCursor(Qt.PointingHandCursor)
            self.visibility_btn.setCheckable(True)
            self.visibility_btn.toggled.connect(self.set_content_hidden)
            zoom_row.addWidget(self.visibility_btn)
            self._refresh_visibility_icon()
            self.zoom_overlay.adjustSize()
            self.zoom_overlay.raise_()
            QTimer.singleShot(0, self._position_zoom_overlay)
        else:
            self.zoom_overlay = None
            zoom_row = QHBoxLayout()
            zoom_row.setContentsMargins(8, 4, 8, 6)
            zoom_row.setSpacing(4)
            zoom_row.addStretch(1)
            zoom_row.addWidget(self.zoom_out_btn)
            zoom_row.addWidget(self.zoom_in_btn)
            layout.addLayout(zoom_row)

        self.zoom_out_btn.clicked.connect(lambda: self._change_font_size(-1))
        self.zoom_in_btn.clicked.connect(lambda: self._change_font_size(1))
        self.info_box.setContextMenuPolicy(Qt.CustomContextMenu)
        self.info_box.customContextMenuRequested.connect(self._show_context_menu)
        # 长任务逐目标播报会无限堆行；保留最近 2000 行，超出时自动丢弃最旧的。
        self.info_box.setMaximumBlockCount(2000)
        if self._privacy is not None:
            self._privacy.changed.connect(self._refresh_privacy)

        self._apply_font()

    def _show_context_menu(self, pos):
        """信息框右键菜单：保留系统复制/全选，只追加清空信息窗口。"""
        if self._content_hidden:
            return
        standard = self.info_box.createStandardContextMenu()
        menu = create_themed_menu(self.info_box, self._light_theme)
        menu.addActions(standard.actions())
        standard.deleteLater()
        menu.addSeparator()
        clear_action = QAction("清空信息窗口", menu)
        clear_action.triggered.connect(self.clear)
        menu.addAction(clear_action)
        menu.exec(self.info_box.viewport().mapToGlobal(pos))

    def append_info(self, text, level="info"):
        """按信息层级写入带颜色的文本到信息框。

        level 支持：
          "info"    — 普通信息（继承主题默认色）
          "success" — 成功信息（不额外着色）
          "warning" — 需注意的设置（琥珀色）
          "error"   — 失败/错误（红色）
        """
        text = str(text)
        if len(self._entries) == 1 and self._entries[0] == ("", "info"):
            self._entries.clear()
        self._entries.extend((line, level) for line in text.split("\n"))
        self._append_rendered(text, level)

    def _append_rendered(self, text, level):
        cursor = self.info_box.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.info_box.document().isEmpty():
            cursor.insertText("\n")

        fmt = QTextCharFormat()
        if level in ("success", "warning", "error"):
            if self._light_theme:
                colors = {
                    "success": QColor("#18864b"),
                    "warning": QColor("#b8860b"),
                    "error": QColor("#c62828"),
                }
            else:
                colors = {
                    "success": QColor("#55d68a"),
                    "warning": QColor("#f0b429"),
                    "error": QColor("#ef5350"),
                }
            if level != "success" or self._color_success_messages:
                fmt.setForeground(colors[level])
        cursor.insertText(self._privacy.text(text) if self._privacy else str(text), fmt)

        self.info_box.setTextCursor(cursor)
        self.info_box.ensureCursorVisible()

    def clear(self):
        """清空信息框内容。"""
        self._entries.clear()
        self.info_box.clear()

    def _refresh_privacy(self):
        bar = self.info_box.verticalScrollBar()
        position, at_end = bar.value(), bar.value() == bar.maximum()
        self.info_box.setUpdatesEnabled(False)
        try:
            self.info_box.clear()
            for text, level in self._entries:
                self._append_rendered(text, level)
            bar.setValue(bar.maximum() if at_end else position)
        finally:
            self.info_box.setUpdatesEnabled(True)

    def set_content_hidden(self, hidden):
        """仅遮住正文视口；文档继续接收消息，按钮与面板尺寸保持可用。"""
        self._content_hidden = bool(hidden)
        self.info_box.viewport().setVisible(not self._content_hidden)
        self.info_box.setTextInteractionFlags(Qt.NoTextInteraction if self._content_hidden else self._info_interaction_flags)
        if self._content_hidden:
            cursor = self.info_box.textCursor()
            cursor.clearSelection()
            self.info_box.setTextCursor(cursor)
            self.info_box.clearFocus()
        if self.visibility_btn is not None:
            with QSignalBlocker(self.visibility_btn):
                self.visibility_btn.setChecked(self._content_hidden)
        self._refresh_visibility_icon()

    def _refresh_visibility_icon(self):
        """主题及隐藏状态变化时同步图标、悬停提示与可访问名称。"""
        if self.visibility_btn is None:
            return
        self.visibility_btn.setIcon(get_visibility_icon(self._content_hidden, self.info_box.palette().color(QPalette.Text)))
        action = "显示信息窗口正文" if self._content_hidden else "临时隐藏信息窗口正文（继续记录）"
        self.visibility_btn.setToolTip(action)
        self.visibility_btn.setAccessibleName(action)

    def _change_font_size(self, delta):
        """内部处理文字缩放，由缩放按钮触发。"""
        self._info_font_delta = max(-3, min(8, self._info_font_delta + delta))
        self._apply_font()
        if self._save_font_delta_callback:
            self._save_font_delta_callback(self._info_font_delta)

    def _apply_font(self):
        """内部设置信息框字体大小。"""
        # 页面切档时会替换管理器，从当前父链获取新基准，局部缩放偏移始终保留。
        self._scale_manager = UiScaleManager.for_widget(self.parentWidget(), self._scale_manager)
        body_pt = self._scale_manager.font_pt()
        font_size = max(8, int(body_pt) + self._info_font_delta)
        self.info_box.setFont(QFont("Consolas", font_size))
        # A widget-local size rule takes precedence over ancestor typography QSS.
        font_rule = f"QPlainTextEdit#downloadInfoBox {{ font-size: {font_size}pt; }}"
        if self.info_box.styleSheet() != font_rule:
            self.info_box.setStyleSheet(font_rule)
        scale = self._scale_manager
        for button in (self.zoom_out_btn, self.zoom_in_btn, self.visibility_btn):
            if button is None:
                continue
            icon_size = 18 if button is self.visibility_btn or not self._floating_zoom_controls else 15
            button.setIconSize(QSize(scale.px(icon_size), scale.px(icon_size)))
            if self._floating_zoom_controls:
                button.setFixedSize(scale.px(26), scale.px(26))
        self._position_zoom_overlay()

    def refresh_font(self):
        """页面主题切换或缩放变化后刷新字体。
        
        保留局部字号偏移，在主题和全局缩放应用后更新组件自身的字号规则。
        """
        self._apply_font()

    def set_light_theme(self, enabled):
        """切换内部主题状态，刷新缩放按钮图标颜色。"""
        self._light_theme = bool(enabled)
        for btn in (self.zoom_out_btn, self.zoom_in_btn):
            icon_path = btn.property("iconPath")
            if icon_path:
                btn.setIcon(get_theme_icon(icon_path, self._light_theme))
        self._refresh_visibility_icon()

    def _position_zoom_overlay(self):
        """将缩放小面板悬浮在信息框右下角，不占用文本布局高度。"""

        if self.zoom_overlay is None:
            return
        self.zoom_overlay.adjustSize()
        # 与信息框右、下内边缘直接对齐，不受文本 viewport 内边距影响。
        x = max(0, self.info_box.width() - self.zoom_overlay.width())
        y = max(0, self.info_box.height() - self.zoom_overlay.height())
        self.zoom_overlay.move(x, y)
        self.zoom_overlay.raise_()

    def resizeEvent(self, event):
        """信息面板尺寸变化后保持悬浮控件贴在右下角。"""

        super().resizeEvent(event)
        self._position_zoom_overlay()

def _create_zoom_button(parent, icon_path, tooltip, light_theme):
    """创建信息面板文字缩放按钮。"""
    btn = QToolButton(parent)
    btn.setObjectName("downloadToolButton")
    btn.setAttribute(Qt.WA_StyledBackground, True)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setToolTip(tooltip)
    btn.setProperty("iconPath", icon_path)
    btn.setIcon(get_theme_icon(icon_path, light_theme))
    btn.setIconSize(QSize(18, 18))
    return btn
