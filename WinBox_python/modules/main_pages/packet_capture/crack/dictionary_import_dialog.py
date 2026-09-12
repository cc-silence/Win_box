"""字典元数据准备与单次事务确认；后台不访问界面或读取字典正文。"""

import logging
from pathlib import Path
from threading import Thread

from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QTreeWidget, QTreeWidgetItem, QHeaderView

from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.common_widgets.common_dialogs import apply_common_dialog_theme, _create_dialog_button, MessageDialog
from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.dialog_theme import create_themed_menu, detect_light_theme


class DictionaryResourcePicker:
    """使用 Qt 的 Windows 原生文件/目录选择器，返回选择，不保存配置。"""

    def __init__(self, parent):
        self.parent = parent
        self.settings_manager = CaptureSettingsManager()

    def choose(self, title, start, *, directory=False):
        if directory:
            selected = QFileDialog.getExistingDirectory(self.parent.window(), title, str(start))
            return [selected] if selected else []
        selected, _ = QFileDialog.getOpenFileNames(
            self.parent.window(), title, str(start),
            "文本字典 (*.txt *.lst *.dic *.wordlist)")
        return selected


class DictionaryImportWorker(QObject):
    """应用拥有信号对象，页面销毁只请求取消；线程结束后在主线程释放对象。"""

    completed = Signal(object)

    def __init__(self, existing, selected, cancel, *, others=(), preset_name="默认"):
        super().__init__(QApplication.instance())
        self.existing, self.selected, self.cancel = existing, tuple(selected), cancel
        self.others, self.preset_name = others, preset_name
        self.thread = Thread(target=self._run, name="WinBoxDictionaryImport", daemon=True)

    def start(self):
        # 页面先接收结果，再释放信号对象，避免结果排队时发送者已销毁。
        self.completed.connect(self.deleteLater)
        self.thread.start()

    def _run(self):
        from modules.crack_services.dictionary_import import prepare_preset_import
        try:
            result = {"plan": prepare_preset_import(self.existing, self.selected, self.cancel,
                                                   self.others, self.preset_name)}
        except InterruptedError:
            result = {"cancelled": True}
        except Exception as exc:
            logging.getLogger(__name__).exception("Dictionary import preparation failed")
            result = {"error": f"字典来源准备失败：{exc}。请检查路径、权限和存储设备后重试。"}
        self.completed.emit(dict(result, token=self.cancel))


class DictionaryDuplicateDialog(FramelessDialog):
    """仅列出疑似项；返回接受路径集合，关闭或取消不提交任何来源。"""

    def __init__(self, suspects, can_accept, parent=None):
        super().__init__("确认疑似重复字典", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.resize(1000, 520)
        self.can_accept = can_accept
        self.accepted_paths = set()
        self.description = QLabel("疑似导入了重复字典：与已有字典的字节大小完全相同。\n"
            "请确认是否重复，再选择导入或跳过。", self)
        self.description.setObjectName("settingsSectionTitle")
        self.description.setToolTip("大小相同不代表内容相同。无重复项照常导入；关闭窗口取消本次导入。")
        self.description.setWordWrap(True)
        self.content_layout.addWidget(self.description)
        self.table = QTreeWidget(self)
        self.table.setObjectName("crackDictionaryList")
        self.table.setColumnCount(4)
        self.table.setHeaderLabels(["字典名称", "字节大小", "新文件路径", "同大小字典路径"])
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.header().setSectionResizeMode(QHeaderView.Interactive)
        self.table.header().setStretchLastSection(True)
        self.table.setColumnWidth(0, 190)
        self.table.setColumnWidth(1, 120)
        self.table.setColumnWidth(2, 260)
        from modules.icon_utils import get_theme_icon
        from modules.config_manager import BASE_DIR
        from modules.crack_services.dictionary_sources import ARCHIVE_SUFFIXES
        for candidate in suspects:
            path = Path(candidate["path"])
            details = candidate.get("match_details", [{"preset": "默认", "path": p} for p in candidate["matches"]])
            item = QTreeWidgetItem([path.name, str(candidate["size"]), str(path),
                "\n".join(dict.fromkeys(d["path"] for d in details))])
            if path.suffix.lower() in ARCHIVE_SUFFIXES:
                item.setText(0, path.name + "（压缩包容器）")
            item.setCheckState(0, Qt.Unchecked)
            item.setData(0, Qt.UserRole, candidate)
            icon = (str(BASE_DIR / "images" / "user_icons" / "icons_software" / "7z.png")
                    if path.suffix.lower() in ARCHIVE_SUFFIXES else ":/icons/images/icons/cil-file.png")
            item.setIcon(0, get_theme_icon(icon, detect_light_theme(self)))
            for column in range(4):
                item.setToolTip(column, item.text(column))
            self.table.addTopLevelItem(item)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._open_menu)
        self.content_layout.addWidget(self.table, 1)
        from modules.common_widgets.checkbox_paint import CheckboxPaintController
        self.attach_checkbox_paint(CheckboxPaintController)
        self.buttons = []
        self.button_layout.setSpacing(10)
        for label, mode in (("全部跳过", "skip"), ("全部导入", "all"), ("导入选中", "selected")):
            style = "settingsMergeButton" if mode == "skip" else "settingsPrimaryButton" if mode == "selected" else "settingsSecondaryButton"
            button = _create_dialog_button(label, self, style)
            button.clicked.connect(lambda _checked=False, value=mode: self._finish(value))
            self.button_layout.addWidget(button)
            self.buttons.append(button)

    def attach_checkbox_paint(self, controller_type):
        """公共控制器完成后按已约定接口挂接，视图与业务层无反向依赖。"""
        self.checkbox_paint = controller_type(self.table, column=0, can_edit=lambda _index: self.can_accept())

    def _finish(self, mode):
        self.checkbox_paint.cancel()
        if not self.can_accept():
            self.reject()
            return
        self.accepted_paths = {self.table.topLevelItem(row).data(0, Qt.UserRole)["path"]
            for row in range(self.table.topLevelItemCount())
            if mode == "all" or (mode == "selected" and self.table.topLevelItem(row).checkState(0) == Qt.Checked)}
        self.accept()

    def _open_menu(self, position):
        item = self.table.itemAt(position)
        if item is None or not self.can_accept():
            return
        candidate = item.data(0, Qt.UserRole)
        menu = create_themed_menu(self, detect_light_theme(self))
        actions = {menu.addAction("打开新文件所在位置"): candidate["path"]}
        for path in candidate["matches"]:
            actions[menu.addAction(f"打开匹配文件所在位置：{path}")] = path
        chosen = menu.exec(self.table.viewport().mapToGlobal(position))
        if chosen not in actions or not self.can_accept():
            return
        from modules.platform_services.windows_shortcuts import select_file_in_explorer
        try:
            select_file_in_explorer(Path(actions[chosen]))
        except (OSError, ValueError) as exc:
            MessageDialog("定位字典失败", f"{actions[chosen]}：{exc}。请检查文件是否存在。", self).exec()
