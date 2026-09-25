"""跑包目标导出弹窗：选格式与输出目录。"""

from pathlib import Path

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QFileDialog,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from modules.display_privacy import PrivacyLabel as QLabel, PrivacyLineEdit as QLineEdit, controller_for
from modules.common_widgets.common_dialogs import apply_common_dialog_theme
from modules.common_widgets.frameless_dialog import FramelessDialog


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
    不可用原因显示在格式下方；预检必须由后台传入。返回值 result() 为
    (格式, 输出目录) 或 None，allow_partial 单独透传后端。
    """

    def __init__(self, targets, default_dir="", parent=None, precomputed_formats=None):
        # 公共弹窗不继承页面的局部 QSS，否则透明无背景、按钮被挤掉。
        super().__init__("导出包", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.set_scaled_size((520, 420), (620, 560))
        self._result = None
        targets = tuple(targets or ())
        privacy = controller_for(self)
        if privacy is not None:
            privacy.register_targets(targets)
        names = ", ".join(
            str(target.ssid or "") or Path(str(target.source or "")).name or "目标"
            for target in list(targets or ())[:3])
        if len(list(targets or ())) > 3:
            names += f"等 {len(list(targets or ()))} 个目标"
        hint = QLabel(f"已选 {len(targets)} 个目标；导出：{names}", self)
        hint.setTextFormat(Qt.PlainText)
        hint.setWordWrap(True)
        self.content_layout.addWidget(hint)
        self._radios = {}
        items = list(targets or ())
        # 后台可传按目标顺序排列的 available_formats(target, True) 结果。
        if precomputed_formats is None:
            raise ValueError("请先在后台准备导出格式。")
        self._format_rows = tuple(precomputed_formats)
        if len(self._format_rows) != len(items):
            raise ValueError("导出预检结果与目标数量不一致。")
        self.partial_check = QCheckBox("允许部分转换（跳过不能转换的记录或目标）", self)
        self.partial_check.setToolTip("通常不勾选。部分信号不能转换、但仍想导出其余可用内容时再开启；导出结果可能不全，结束后请查看跳过了哪些内容。")
        self._availability = {}
        formats = QWidget(self)
        format_layout = QVBoxLayout(formats)
        format_layout.setContentsMargins(0, 0, 0, 0)
        for fmt in ("22000", "hccapx", "source"):
            rows = [next(row for row in result if row[0] == fmt) for result in self._format_rows]
            label = rows[0][1] if rows else fmt
            strict = bool(rows) and all(row[2] and "部分转换需要" not in row[3] for row in rows)
            partial = any(row[2] for row in rows)
            self._availability[fmt] = (strict, partial)
            radio = QRadioButton(label, self)
            radio.setToolTip({
                "22000": "用于本软件或新版 Hashcat 跑包时选这个，通常是首选。",
                "hccapx": "其他旧版跑包软件明确要求这种格式时才选；部分数据无法转换。",
                "source": "需要保留原始包或交给其他软件检查时选这个。原始文件必须仍然存在。",
            }[fmt])
            radio.setEnabled(strict)
            format_layout.addWidget(radio)
            details = QLabel("\n".join(f"{self._display_name(target)}：{row[3]}"
                                      for target, row in zip(items, rows)), self)
            details.setWordWrap(True)
            details.setTextFormat(Qt.PlainText)
            format_layout.addWidget(details)
            self._radios[fmt] = radio
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(formats)
        scroll.setMinimumHeight(180)
        scroll.setMaximumHeight(360)
        self.content_layout.addWidget(scroll)
        self.content_layout.addWidget(self.partial_check)
        self.partial_check.toggled.connect(self._refresh_formats)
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
        self.dir_edit.setProperty("winboxPathDrop", True)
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
        self._refresh_formats()

    @property
    def allow_partial(self):
        """父页面须将此值透传 export_targets 的 allow_partial 参数。"""
        return self.partial_check.isChecked()

    def _refresh_formats(self):
        """只根据已准备的结果刷新控件，不在点击时读文件。"""
        for fmt, radio in self._radios.items():
            radio.setEnabled(self._availability[fmt][int(self.allow_partial)])
        if not any(r.isChecked() and r.isEnabled() for r in self._radios.values()):
            for radio in self._radios.values():
                if radio.isEnabled():
                    radio.setChecked(True)
                    break
        if hasattr(self, "ok_button"):
            self.ok_button.setEnabled(any(r.isEnabled() for r in self._radios.values()))

    @staticmethod
    def _display_name(target):
        """目标显示名，与表格信号列口径一致。"""

        return str(target.ssid or "") or Path(str(target.source or "")).name or "目标"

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


class ExportProgressDialog(FramelessDialog):
    """运行既有后台任务，取消或关闭只请求停止，收到清理结果才结束弹窗。"""

    def __init__(self, job, service, parent=None):
        super().__init__("导出预检" if job.kind == "preflight" else "导出包", parent,
                         inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.job = job
        self.service = service
        self._running = False
        self.label = QLabel("正在后台处理，可随时取消。", self)
        self.content_layout.addWidget(self.label)
        self.cancel_button = _dialog_button("取消", self, False)
        self.cancel_button.clicked.connect(self.reject)
        self.button_layout.addWidget(self.cancel_button)
        job.settled.connect(self._settled)

    def exec(self):
        self._running = True
        if not self.job.start_for(self.service):
            self._running = False
            return self.Rejected
        return super().exec()

    def reject(self):
        if self._running:
            self.job.cancel.set()
            self.label.setText("正在取消并清理临时文件…")
            self.cancel_button.setEnabled(False)
        else:
            super().reject()

    def closeEvent(self, event):
        if self._running:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)

    @Slot(object)
    def _settled(self, job):
        self._running = False
        if job.cancel.is_set() or job.error or self.service._shutting_down:
            super().reject()
        else:
            self.accept()


__all__ = ["ExportPackageDialog", "ExportProgressDialog"]
