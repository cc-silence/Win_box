"""常用脚本运行前的阅读确认，仅管理界面，不启动进程。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QLabel

from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog


class QuickSettingsConfirmationDialog(ConfirmDialog):
    """复用公共主题；只有本次勾选已了解后才允许确定。"""

    def __init__(self, name, message, parent=None):
        super().__init__(f"运行前确认：{name}", message, parent)
        for label in self.findChildren(QLabel, "settingsHint"):
            label.setTextFormat(Qt.PlainText)
        self.acknowledge_check = QCheckBox("我已了解清楚", self)
        self.content_layout.addWidget(self.acknowledge_check)
        self.yes_button.setProperty("dialogAcceptButton", True)
        self.yes_button.setEnabled(False)
        self.acknowledge_check.toggled.connect(self.yes_button.setEnabled)

    def keyPressEvent(self, event):
        """未勾选时不让回车落到系统默认按钮上。"""
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not self.acknowledge_check.isChecked():
            event.accept()
            return
        super().keyPressEvent(event)

    def accept(self):
        """同时拦截按钮和回车的确认路径，不依赖按钮外观。"""
        if self.acknowledge_check.isChecked():
            super().accept()


def confirm_script_run(item, parent=None):
    """根据条目设置询问用户；取消或信息缺失均不允许运行。"""
    if not item.confirmation_required:
        return True
    message = item.confirmation_message.strip()
    if not message:
        dialog = MessageDialog("无法运行", "该脚本已开启运行前确认，但确认信息为空。请在编辑常用脚本中补充确认信息。", parent)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
        return False
    dialog = QuickSettingsConfirmationDialog(item.name, message, parent)
    try:
        return dialog.exec() == QDialog.Accepted
    finally:
        dialog.deleteLater()
