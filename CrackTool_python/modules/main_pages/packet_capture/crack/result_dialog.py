"""跑出密码的结果弹窗：明文展示一次 + 结果文件路径 + 复制。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from modules.display_privacy import PrivacyLabel as QLabel, PrivacyLineEdit as QLineEdit, controller_for
from modules.common_widgets.common_dialogs import apply_common_dialog_theme
from modules.common_widgets.frameless_dialog import FramelessDialog


class CrackResultDialog(FramelessDialog):
    """显示单次跑出的密码；关闭即忘，不做任何持久化。

    参数 display 是目标显示名；password 是明文（调用方取后即删）；
    result_file 是落盘路径。复制按钮只进剪贴板，不写日志。
    """

    def __init__(self, display, password, result_file, parent=None):
        super().__init__("跑出密码", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.set_scaled_size((520, 240), (620, 300))
        privacy = controller_for(self)
        if privacy is not None:
            privacy.register_values((display,))
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        target = QLabel(f"目标：{display}", self)
        target.setObjectName("captureFormLabel")
        target.setWordWrap(True)
        body.addWidget(target)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.password_edit = QLineEdit(self)
        self.password_edit.setObjectName("captureLineEdit")
        self.password_edit.setText(str(password or ""))
        self.password_edit.setReadOnly(True)
        self.password_edit.setToolTip("跑出的密码明文；关闭本窗口后界面不再保留。")
        copy_button = QPushButton("复制", self)
        copy_button.setObjectName("settingsSecondaryButton")
        copy_button.setMinimumSize(88, 32)
        copy_button.setCursor(Qt.PointingHandCursor)
        copy_button.setToolTip("复制密码到剪贴板。")
        copy_button.clicked.connect(self._copy_password)
        row.addWidget(self.password_edit, 1)
        row.addWidget(copy_button)
        body.addLayout(row)
        file_label = QLabel(f"已存入：{result_file}", self)
        file_label.setObjectName("captureDescription")
        file_label.setWordWrap(True)
        body.addWidget(file_label)
        hint = QLabel("密码只在结果文件与本窗口出现，不进普通日志与配置。", self)
        hint.setObjectName("captureDescription")
        hint.setWordWrap(True)
        body.addWidget(hint)
        self.content_layout.addLayout(body)
        self.ok_button = QPushButton("知道了", self)
        self.ok_button.setObjectName("settingsPrimaryButton")
        self.ok_button.setMinimumSize(88, 32)
        self.ok_button.setCursor(Qt.PointingHandCursor)
        self.ok_button.clicked.connect(self.accept)
        self.button_layout.addWidget(self.ok_button)

    def _copy_password(self):
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.password_edit.text())


__all__ = ["CrackResultDialog"]
