"""\u672c\u673a\u5f55\u5165 R2 \u53d1\u5e03\u5bc6\u94a5\uff0c\u4e0d\u8f93\u51fa\u5230\u7ec8\u7aef\u6216\u6587\u4ef6\u3002"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QFormLayout
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.common_widgets.common_dialogs import apply_common_dialog_theme
from modules.settings_pages.settings_widgets import create_settings_button
from modules.platform_services.publisher_credentials import read_credential, save_credential

RESULT = ROOT / "build" / "app-update-logs" / "r2_setup_result.json"


class PublisherSetupDialog(FramelessDialog):
    """\u7528\u6237\u4ec5\u590d\u5236 R2 \u4e24\u4e2a\u5bc6\u94a5\uff0c\u8d26\u53f7\u4ece\u5df2\u6388\u6743\u914d\u7f6e\u8bfb\u53d6\u3002"""
    def __init__(self):
        super().__init__("\u0057inBox \u66f4\u65b0\u53d1\u5e03\u8bbe\u7f6e", inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, None)
        self.set_scaled_size((560, 300), (650, 340))
        hint = QLabel("\u8bf7\u628a Cloudflare R2 \u521b\u5efa\u4ee4\u724c\u540e\u663e\u793a\u7684\u4e24\u9879\u503c\u590d\u5236\u5230\u4e0b\u9762\u3002\n"
                      "\u5bc6\u94a5\u53ea\u4fdd\u5b58\u5728\u5f53\u524d Windows \u7528\u6237\u7684\u7cfb\u7edf\u51ed\u636e\u5e93\uff0c\u4e0d\u4f1a\u5199\u5165\u5b89\u88c5\u5305\u6216\u65e5\u5fd7\u3002", self)
        hint.setWordWrap(True)
        self.content_layout.addWidget(hint)
        form = QFormLayout()
        self.account = QLineEdit(read_credential("CLOUDFLARE_ACCOUNT_ID"), self)
        self.account.setReadOnly(True)
        self.access = QLineEdit(self)
        self.secret = QLineEdit(self)
        self.secret.setEchoMode(QLineEdit.Password)
        self.access.setMaxLength(128)
        self.secret.setMaxLength(128)
        for field in (self.account, self.access, self.secret):
            field.setObjectName("settingsLineEdit")
        form.addRow("\u8d26\u53f7\uff08\u5df2\u81ea\u52a8\u586b\u5199\uff09", self.account)
        form.addRow("\u8bbf\u95ee\u5bc6\u94a5 ID\uff08Access Key ID\uff09", self.access)
        form.addRow("\u8bbf\u95ee\u5bc6\u94a5\uff08Secret Access Key\uff09", self.secret)
        self.content_layout.addLayout(form)
        self.status = QLabel("\u6743\u9650\u8bf7\u9009\u201c\u5bf9\u8c61\u8bfb\u5199\u201d\uff0c\u4ec5\u9650 winbox-updates \u5b58\u50a8\u6876\u3002", self)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.content_layout.addWidget(self.status)
        save = create_settings_button("\u4fdd\u5b58", self, "primary")
        cancel = create_settings_button("\u53d6\u6d88", self, "secondary")
        save.clicked.connect(self._save)
        cancel.clicked.connect(self.reject)
        self.button_layout.addWidget(save)
        self.button_layout.addWidget(cancel)

    def _save(self):
        access, secret = self.access.text().strip(), self.secret.text().strip()
        if not (16 <= len(access) <= 128 and 16 <= len(secret) <= 128) or any(c.isspace() for c in access + secret):
            self.status.setText("\u8bf7\u590d\u5236 R2 \u7ed3\u679c\u9875\u5b8c\u6574\u7684 Access Key ID \u548c Secret Access Key\uff0c\u4e0d\u662f\u666e\u901a API \u4ee4\u724c\u3002")
            return
        try:
            save_credential("AWS_ACCESS_KEY_ID", access)
            save_credential("AWS_SECRET_ACCESS_KEY", secret)
        except OSError:
            self.status.setText("\u4fdd\u5b58\u5230 Windows \u51ed\u636e\u5e93\u5931\u8d25\uff0c\u8bf7\u91cd\u8bd5\u3002")
            return
        self.access.clear()
        self.secret.clear()
        self.accept()


def main():
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text('{"status":"awaiting_input"}\n', encoding="utf-8")
    app = QApplication(sys.argv)
    dialog = PublisherSetupDialog()
    saved = dialog.exec() == dialog.Accepted
    RESULT.write_text(json.dumps({"status": "saved" if saved else "cancelled"}) + "\n", encoding="utf-8")
    return 0 if saved else 1


if __name__ == "__main__":
    raise SystemExit(main())
