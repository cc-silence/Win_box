"""跑包目标导出弹窗：选格式与输出目录。"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
)

from modules.common_widgets.common_dialogs import apply_common_dialog_theme
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.crack_services.export_package import available_formats


def _dialog_button(text, parent, primary):
    """创建公用主题弹窗按钮；与确认导入弹窗同款 objectName，直接吃公共主题。"""

    button = QPushButton(str(text), parent)
    button.setObjectName("settingsPrimaryButton" if primary else "settingsSecondaryButton")
    button.setMinimumSize(88, 32)
    button.setCursor(Qt.PointingHandCursor)
    button.setAutoDefault(False)
    return button


class ExportPackageDialog(FramelessDialog):
    """选择导出格式与输出目录；取消返回 None。

    参数 targets 是待导出的跑包目标；default_dir 是默认输出目录。
    不可用格式直接禁用并在悬停里写清原因。返回值 result() 为
    (格式, 输出目录) 或 None。
    """

    def __init__(self, targets, default_dir="", parent=None):
        # 公共弹窗不继承页面的局部 QSS，否则透明无背景、按钮被挤掉。
        super().__init__("导出包", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.setMinimumSize(520, 200)
        self._result = None
        names = ", ".join(
            str(target.ssid or "") or Path(str(target.source or "")).name or "目标"
            for target in list(targets or ())[:3])
        if len(list(targets or ())) > 3:
            names += f"等 {len(list(targets or ()))} 个目标"
        hint = QLabel(f"导出：{names}", self)
        hint.setWordWrap(True)
        self.content_layout.addWidget(hint)
        self._radios = {}
        items = list(targets or ())
        for fmt in ("22000", "hccapx", "source"):
            label, blocked = self._format_state(items, fmt)
            radio = QRadioButton(label, self)
            radio.setEnabled(bool(items) and not blocked)
            if blocked:
                radio.setToolTip("；".join(f"{name}：{reason}" for name, reason in blocked))
            self.content_layout.addWidget(radio)
            self._radios[fmt] = radio
        for radio in self._radios.values():
            if radio.isEnabled():
                radio.setChecked(True)
                break
        dir_label = QLabel("输出目录", self)
        self.content_layout.addWidget(dir_label)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.dir_edit = QLineEdit(self)
        self.dir_edit.setText(str(default_dir or ""))
        self.dir_edit.setToolTip("导出的包保存到这个目录。")
        # 图标按钮依赖页面 QSS 尺寸规则，在无边框弹窗里会塌成空白；
        # 弹窗内统一用文字按钮。
        browse = _dialog_button("浏览…", self, False)
        browse.clicked.connect(self._choose_dir)
        row.addWidget(self.dir_edit, 1)
        row.addWidget(browse)
        self.content_layout.addLayout(row)
        self.ok_button = _dialog_button("确认导出", self, True)
        self.cancel_button = _dialog_button("取消", self, False)
        self.ok_button.clicked.connect(self._confirm)
        self.cancel_button.clicked.connect(self.reject)
        self.button_layout.addWidget(self.ok_button)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(self.cancel_button)

    @staticmethod
    def _display_name(target):
        """目标显示名，与表格信号列口径一致。"""

        return str(target.ssid or "") or Path(str(target.source or "")).name or "目标"

    @classmethod
    def _format_state(cls, targets, fmt):
        """某格式是否对全部目标可用；返回 (说明, [(目标名, 原因)])。"""

        label, blocked = fmt, []
        for target in targets:
            for row_fmt, row_label, enabled, reason in available_formats(target):
                if row_fmt != fmt:
                    continue
                label = row_label
                if not enabled:
                    blocked.append((cls._display_name(target), reason))
        return label, blocked

    def _choose_dir(self):
        selected = QFileDialog.getExistingDirectory(
            self.window(), "选择导出目录", self.dir_edit.text().strip() or str(Path.home()))
        if selected:
            self.dir_edit.setText(selected)

    def _confirm(self):
        for fmt, radio in self._radios.items():
            if radio.isChecked() and radio.isEnabled():
                directory = self.dir_edit.text().strip()
                if not directory:
                    self.dir_edit.setFocus()
                    return
                self._result = (fmt, directory)
                self.accept()
                return

    def result(self):
        """返回 (格式, 输出目录)，取消则返回 None。"""

        return self._result


__all__ = ["ExportPackageDialog"]
