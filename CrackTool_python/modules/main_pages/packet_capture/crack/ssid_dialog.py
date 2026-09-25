"""导入 cap 类文件时的信号名确认弹窗。"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QLineEdit, QPushButton, QLabel

from modules.display_privacy import PrivacyLabel as QLabel, PrivacyLineEdit as QLineEdit, controller_for
from modules.common_widgets.common_dialogs import apply_common_dialog_theme
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.crack_services.hash_import import guess_ssid


def _dialog_button(text, parent, primary):
    """创建公用主题弹窗按钮；与 ConfirmDialog 同款 objectName，直接吃公共主题。"""

    button = QPushButton(str(text), parent)
    button.setObjectName("settingsPrimaryButton" if primary else "settingsSecondaryButton")
    button.setMinimumSize(88, 32)
    button.setCursor(Qt.PointingHandCursor)
    button.setAutoDefault(False)
    return button


class SsidConfirmDialog(FramelessDialog):
    """逐个确认 cap 文件的信号名；转 22000 离不开 SSID。

    参数 cap_files 是信标中找不到信号名的源文件列表（调用方已预识别过）。
    确认返回 {绝对路径: 信号名}；取消返回空字典。隐藏网络的信号名只能手填。
    """

    def __init__(self, cap_files, parent=None, *, diagnostics=None):
        # 公共弹窗不继承页面的局部 QSS，否则透明无背景、按钮被挤掉。
        super().__init__("确认信号名", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.set_scaled_size((520, 260), (620, 380))
        privacy = controller_for(self)
        if privacy is not None:
            privacy.register_values(value for raw in cap_files or ()
                                    for value in (Path(str(raw)).name, guess_ssid(str(raw))))
        self.edits = {}
        self.validation_labels = {}
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        for raw in cap_files or ():
            path = str(raw)
            edit = QLineEdit(self, sensitive=True)
            edit.setObjectName("captureLineEdit")
            edit.setText(guess_ssid(path))
            reason = (diagnostics or {}).get(path, "未识别到可用信号名，请填写真实名称。")
            edit.setToolTip(reason)
            form.addRow(QLabel(Path(path).name, self), edit)
            label = QLabel(reason, self)
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            form.addRow(label)
            self.edits[path] = edit
            self.validation_labels[path] = label
        self.content_layout.addLayout(form)
        self.ok_button = _dialog_button("确认导入", self, True)
        self.cancel_button = _dialog_button("取消", self, False)
        self.ok_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.reject)
        self.button_layout.addWidget(self.ok_button)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(self.cancel_button)

    def accept(self):
        """确认前校验真实 SSID 字节长度，错误在对应行显示并保留输入。"""
        for path, edit in self.edits.items():
            text = edit.text()
            if not text or text == "__hidden__" or len(text.encode("utf-8")) > 32:
                self.validation_labels[path].setText("请填写真实信号名（SSID），长度须为 1–32 字节。")
                edit.setFocus()
                return
        super().accept()

    def ssid_map(self):
        """返回 {规范化绝对路径: 信号名}；空输入保持为空。

        键统一走 str(Path()) 规范分隔符，与 hash_import 的查询口径一致，
        否则 QFileDialog 的正斜杠与 Path 反斜杠对不上，cap 永远报缺信号名。
        """

        from pathlib import Path as _Path

        result = {}
        for path, edit in self.edits.items():
            result[str(_Path(str(path)))] = edit.text()
        privacy = controller_for(self)
        if privacy is not None:
            privacy.register_values(result.values())
        return result


__all__ = ["SsidConfirmDialog"]
