"""目标分组名称编辑，沿用公共无边框弹窗主题。"""

from PySide6.QtCore import Qt
from modules.display_privacy import PrivacyLineEdit as QLineEdit
from modules.common_widgets.common_dialogs import apply_common_dialog_theme
from modules.common_widgets.frameless_dialog import FramelessDialog
from .ssid_dialog import _dialog_button


class GroupNameDialog(FramelessDialog):
    """确认非空名称；取消不改变服务状态。"""

    def __init__(self, name, parent=None):
        super().__init__("分组名称", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.set_scaled_size((460, 220))
        self.edit = QLineEdit(self)
        self.edit.setText(name)
        self.edit.setMaxLength(128)
        self.content_layout.addWidget(self.edit)
        accept = _dialog_button("确认", self, True)
        accept.setProperty("dialogAcceptButton", True)
        cancel = _dialog_button("取消", self, False)
        accept.setEnabled(bool(name.strip()))
        self.edit.textChanged.connect(lambda text: accept.setEnabled(bool(text.strip())))
        accept.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        self.button_layout.addWidget(accept)
        self.button_layout.setSpacing(8)
        self.button_layout.addWidget(cancel)

    def accept(self):
        """键盘确认与按钮使用同一非空校验，空白名称留在原弹窗。"""
        if self.edit.text().strip():
            super().accept()

    def keyPressEvent(self, event):
        """空名称时消耗确认键，避免 Qt 改为触发其他默认按钮。"""
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.accept()
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event):
        """显示后聚焦名称并全选，允许直接键入替换。"""
        super().showEvent(event)
        self.edit.setFocus(Qt.OtherFocusReason)
        self.edit.selectAll()
