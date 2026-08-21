"""共享信息面板组件。

为 SoftwareDownloadPage 和 SoftwareUpdatePage 提供统一的信息展示面板，
包含只读 QPlainTextEdit 和文字缩放控件。

主要作用：消除下载页和更新页之间信息面板的重复布局和样式代码。
"""

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QToolButton,
    QVBoxLayout,
)

from modules.icon_utils import get_theme_icon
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
                 initial_font_delta=0, save_font_delta_callback=None):
        super().__init__(parent)
        self.setObjectName("downloadInfoPanel")
        self._light_theme = light_theme
        self._scale_manager = scale_manager
        self._save_font_delta_callback = save_font_delta_callback
        self._info_font_delta = initial_font_delta

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 只读信息文本框，所有 append_info 写入的内容都会显示在这里
        self.info_box = QPlainTextEdit(self)
        self.info_box.setObjectName("downloadInfoBox")
        self.info_box.setAttribute(Qt.WA_StyledBackground, True)
        self.info_box.setReadOnly(True)
        self.info_box.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self.info_box))
        self.info_box.setHorizontalScrollBar(AutoHideScrollBar(Qt.Horizontal, self.info_box))
        self.info_box.setPlaceholderText(placeholder_text)
        self.info_box.setPlainText(default_text)
        layout.addWidget(self.info_box, 1)

        # 底部文字缩放行：左撑开 + 标签 + 缩小按钮 + 放大按钮
        zoom_row = QHBoxLayout()
        zoom_row.setContentsMargins(8, 4, 8, 6)
        zoom_row.setSpacing(4)

        zoom_label = QLabel("文字缩放", self)
        zoom_label.setObjectName("downloadInfoZoomLabel")

        self.zoom_out_btn = _create_zoom_button(
            self, ":/icons/images/icons/cil-zoom-out.png", zoom_out_tooltip,
            self._light_theme,
        )
        self.zoom_in_btn = _create_zoom_button(
            self, ":/icons/images/icons/cil-zoom-in.png", zoom_in_tooltip,
            self._light_theme,
        )

        zoom_row.addStretch(1)
        zoom_row.addWidget(zoom_label)
        zoom_row.addWidget(self.zoom_out_btn)
        zoom_row.addWidget(self.zoom_in_btn)
        layout.addLayout(zoom_row)

        self.zoom_out_btn.clicked.connect(lambda: self._change_font_size(-1))
        self.zoom_in_btn.clicked.connect(lambda: self._change_font_size(1))

        self._apply_font()

    def append_info(self, text, level="info"):
        """按信息层级写入带颜色的文本到信息框。

        level 支持：
          "info"    — 普通信息（继承主题默认色）
          "success" — 成功信息（不额外着色）
          "warning" — 需注意的设置（琥珀色）
          "error"   — 失败/错误（红色）
        """
        cursor = self.info_box.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if self.info_box.toPlainText():
            cursor.insertText("\n")

        fmt = QTextCharFormat()
        if level in ("warning", "error"):
            if self._light_theme:
                colors = {
                    "warning": QColor("#b8860b"),
                    "error": QColor("#c62828"),
                }
            else:
                colors = {
                    "warning": QColor("#f0b429"),
                    "error": QColor("#ef5350"),
                }
            fmt.setForeground(colors[level])
        cursor.insertText(str(text), fmt)

        self.info_box.setTextCursor(cursor)
        self.info_box.ensureCursorVisible()

    def clear(self):
        """清空信息框内容。"""
        self.info_box.clear()

    def _change_font_size(self, delta):
        """内部处理文字缩放，由缩放按钮触发。"""
        self._info_font_delta = max(-3, min(8, self._info_font_delta + delta))
        self._apply_font()
        if self._save_font_delta_callback:
            self._save_font_delta_callback(self._info_font_delta)

    def _apply_font(self):
        """内部设置信息框字体大小。"""
        body_pt = 10
        if self._scale_manager is not None:
            body_pt = self._scale_manager.font_pt()
        font_size = max(8, int(body_pt) + self._info_font_delta)
        self.info_box.setFont(QFont("Consolas", font_size))

    def refresh_font(self):
        """页面主题切换或缩放变化后刷新字体。
        
        setStyleSheet 不会重置 setFont() 设置的字体，但缩放管理器
        可能在主题切换时更新，所以页面应该在 _apply_styles() 后调用此方法。
        """
        self._apply_font()

    def set_light_theme(self, enabled):
        """切换内部主题状态，刷新缩放按钮图标颜色。"""
        self._light_theme = bool(enabled)
        for btn in (self.zoom_out_btn, self.zoom_in_btn):
            icon_path = btn.property("iconPath")
            if icon_path:
                btn.setIcon(get_theme_icon(icon_path, self._light_theme))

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
