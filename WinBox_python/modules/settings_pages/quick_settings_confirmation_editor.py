"""编辑常用脚本的确认信息，取消时不改变外层表单。"""

from PySide6.QtWidgets import QTextEdit

from modules.common_widgets.common_dialogs import apply_common_dialog_theme
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.settings_pages.settings_widgets import create_dialog_ok_cancel_buttons, create_hint_label


class QuickSettingsConfirmationEditor(FramelessDialog):
    """用多行纯文本编辑运行前要展示的提示，不直接写配置。"""

    def __init__(self, message="", parent=None):
        super().__init__("编辑确认信息", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.set_scaled_size((460, 280), (640, 420))
        self.content_layout.addWidget(create_hint_label("运行脚本前会展示以下内容，用户勾选“我已了解清楚”后才能确定运行。", self))
        self.message_edit = QTextEdit(self)
        self.message_edit.setAcceptRichText(False)
        self.message_edit.setPlaceholderText("请填写用途、影响或操作前需要了解的注意事项")
        self.message_edit.setPlainText(message)
        self.content_layout.addWidget(self.message_edit, 1)
        self.ok_button, cancel_button = create_dialog_ok_cancel_buttons(self)
        self.ok_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)
        self.message_edit.textChanged.connect(self._update_accept_state)
        self._update_accept_state()
        self.button_layout.addWidget(self.ok_button)
        self.button_layout.addWidget(cancel_button)

    def _update_accept_state(self):
        """空白信息不能保存为确认内容。"""
        self.ok_button.setEnabled(bool(self.message_edit.toPlainText().strip()))

    def accept(self):
        """字段校验同时适用于鼠标与键盘确认。"""
        if self.message_edit.toPlainText().strip():
            super().accept()

    def message(self):
        """返回本次编辑的纯文本，由外层确定是否采用。"""
        return self.message_edit.toPlainText().strip()
