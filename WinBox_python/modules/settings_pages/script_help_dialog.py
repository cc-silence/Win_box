"""脚本帮助弹窗。

主要作用：提供设置窗口“脚本开发帮助文档”的无边框弹窗。
输入参数：show_script_help_dialog(parent) 的 parent 是设置窗口或其他 Qt 父控件。
返回值：无。副作用：会创建并执行一个模态帮助弹窗，不修改配置或外部文件。
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import QTextBrowser

from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.settings_pages.dialog_lifetime import temporary_dialog
from modules.settings_pages.script_help_content import get_help_html
from .settings_widgets import create_settings_button


class ScriptHelpBrowser(QTextBrowser):
    """脚本帮助文档浏览器。

    主要作用：让 QTextDocument 的排版宽度始终等于浏览器可视区域宽度。
    输入参数：parent 是 Qt 父控件。
    返回值：无。
    副作用：窗口缩放或重新设置 HTML 后会更新文档 textWidth，避免长 pre/code/table
    把文档撑宽，导致右侧出现空白区域。
    注意：这里只处理帮助文档显示，不修改配置或外部文件。
    """

    def _sync_document_width(self):
        # QTextBrowser 的 lineWrapMode 不会自动限制 HTML 文档的理想宽度；
        # 手动设置 textWidth，确保内容宽度跟随当前可视区域。
        self.document().setTextWidth(max(1, self.viewport().width() - 2))

    def setHtml(self, html):
        super().setHtml(html)
        self._sync_document_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_document_width()


def show_script_help_dialog(parent):
    """显示脚本开发帮助文档弹窗。

    输入参数：parent 是父窗口，用于继承模态关系和当前主题样式。
    返回值：无。
    副作用：会创建 FramelessDialog 并阻塞到用户关闭弹窗。
    """
    with temporary_dialog(FramelessDialog("脚本开发帮助文档", parent)) as dialog:
        dialog.set_scaled_size((600, 400), (780, 560))

        browser = ScriptHelpBrowser(dialog.window_frame)
        browser.setObjectName("scriptHelpBrowser")
        browser.setOpenExternalLinks(True)
        browser.setReadOnly(True)
        browser.setLineWrapMode(QTextBrowser.WidgetWidth)
        text_option = QTextOption()
        text_option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        browser.document().setDefaultTextOption(text_option)
        browser.setHtml(get_help_html())
        browser.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        browser.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        dialog.content_layout.setContentsMargins(0, 0, 0, 0)
        dialog.content_layout.setSpacing(0)
        dialog.content_layout.addWidget(browser)

        close_btn = create_settings_button("关闭", dialog.window_frame, "secondary")
        close_btn.setMinimumHeight(30)
        close_btn.setFixedWidth(80)
        close_btn.clicked.connect(dialog.close)
        dialog.button_layout.addWidget(close_btn)

        dialog.close_btn.clicked.connect(dialog.close)
        dialog.exec()
