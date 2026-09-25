"""字典元数据准备、重复提示与批量移动；后台不访问界面或读取字典正文。"""

import errno
import logging
import os
import shutil
import stat
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4

from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtWidgets import (QApplication, QFileDialog, QHeaderView, QLabel,
                               QProgressBar, QTreeWidget, QTreeWidgetItem)

from modules.display_privacy import PrivacyLabel as QLabel, PrivacyLineEdit as QLineEdit, controller_for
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
        selected, _ = QFileDialog.getOpenFileNames(self.parent.window(), title, str(start), "文本字典 (*.txt *.lst *.dic *.wordlist)")
        return selected


class DictionaryImportWorker(QObject):
    """应用拥有信号对象，页面销毁只请求取消；线程结束后在主线程释放对象。"""

    completed = Signal(object)
    hashProgress = Signal(int, int, str)

    def __init__(self, existing, selected, cancel, *, others=(), preset_name="默认"):
        super().__init__(QApplication.instance())
        self.existing, self.selected, self.cancel = existing, tuple(selected), cancel
        self.others, self.preset_name = others, preset_name
        self.thread = Thread(target=self._run, name="WinBoxDictionaryImport", daemon=True)

    def start(self):
        self.completed.connect(self.deleteLater)
        self.thread.start()

    def _run(self):
        from modules.crack_services.dictionary_import import prepare_preset_import
        try:
            result = {"plan": prepare_preset_import(self.existing, self.selected, self.cancel, self.others, self.preset_name,
                progress=lambda current, total, path: self.hashProgress.emit(current, total, str(path)))}
        except InterruptedError:
            result = {"cancelled": True}
        except Exception as exc:
            logging.getLogger(__name__).exception("Dictionary import preparation failed")
            result = {"error": f"字典来源准备失败：{exc}。请检查路径、权限和存储设备后重试。"}
        self.completed.emit(dict(result, token=self.cancel))


class DictionaryHashProgressDialog(FramelessDialog):
    """仅展示后台哈希进度；关闭即请求取消，不阻塞导入完成信号。"""

    def __init__(self, cancel, parent=None):
        super().__init__("核对重复字典", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.set_scaled_size((500, 230), (520, 240))
        self.content_layout.setContentsMargins(20, 14, 20, 8)
        self.content_layout.setSpacing(10)
        self._cancel = cancel
        self.label = QLabel("发现疑似重复字典，正在核对文件内容。", self)
        self.label.setObjectName("settingsSectionTitle")
        self.label.setWordWrap(True)
        self.content_layout.addWidget(self.label)
        self.path_label = QLabel("准备读取文件…", self)
        self.path_label.setObjectName("settingsHint")
        self.path_label.setWordWrap(True)
        self.content_layout.addWidget(self.path_label)
        self.progress = QProgressBar(self)
        self.progress.setObjectName("dictionaryTaskProgressBar")
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        self.content_layout.addWidget(self.progress)
        self.cancel_button = _create_dialog_button("取消", self, "settingsSecondaryButton")
        self.cancel_button.clicked.connect(self.reject)
        self.button_layout.addWidget(self.cancel_button)

    def update_progress(self, current, total, path):
        self.progress.setRange(0, 0)
        self.path_label.setText(f"{Path(path).name}  ·  第 {current}/{total} 个")
        self.path_label.setToolTip(str(path))

    def reject(self):
        if self._cancel.is_set():
            return
        self._cancel.set()
        self.label.setText("正在取消…")
        self.path_label.setText("已添加的字典不会变化。")
        self.cancel_button.setEnabled(False)

    def closeEvent(self, event):
        self.reject()
        event.ignore()


def _unique_move_destination(folder, source):
    """返回不覆盖既有文件的移动目标。"""

    target = folder / source.name
    sequence = 2
    while target.exists():
        target = folder / f"{source.stem}（重复 {sequence}）{source.suffix}"
        sequence += 1
    return target


def _move_regular_file(source, target, cancel, progress):
    """同盘原子移动，跨盘分块复制并报告真实字节进度。"""

    source = Path(source)
    target = Path(target)
    metadata = source.lstat()
    if source.is_symlink() or not stat.S_ISREG(metadata.st_mode):
        raise ValueError("文件已不存在或不是普通文件")
    signature = (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns)
    if cancel.is_set():
        raise InterruptedError("移动已取消")
    try:
        source.rename(target)
        progress(metadata.st_size, metadata.st_size)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
            raise

    temporary = target.parent / f".{target.name}.winbox-move-{uuid4().hex}.part"
    copied = 0
    try:
        with source.open("rb") as reader, temporary.open("xb") as writer:
            while True:
                if cancel.is_set():
                    raise InterruptedError("移动已取消")
                block = reader.read(4 * 1024 * 1024)
                if not block:
                    break
                writer.write(block)
                copied += len(block)
                progress(copied, metadata.st_size)
            writer.flush()
            os.fsync(writer.fileno())
        shutil.copystat(source, temporary, follow_symlinks=False)
        current = source.stat()
        if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) != signature:
            raise OSError("源文件在移动过程中发生变化")
        if cancel.is_set():
            raise InterruptedError("移动已取消")
        temporary.replace(target)
        try:
            source.unlink()
        except OSError:
            target.unlink(missing_ok=True)
            raise
    finally:
        temporary.unlink(missing_ok=True)


class DictionaryMoveWorker(QObject):
    """后台移动重复字典；同盘快速改名，跨盘复制时持续报告字节进度。"""

    progressChanged = Signal(object)
    completed = Signal(object)

    def __init__(self, duplicates, destination):
        super().__init__(QApplication.instance())
        self.duplicates = tuple(duplicates)
        self.destination = Path(destination)
        self.cancel = Event()
        self.thread = Thread(target=self._run, name="WinBoxDictionaryMove", daemon=True)

    def start(self):
        self.completed.connect(self.deleteLater)
        self.thread.start()

    def _run(self):
        moved, failures, remaining = 0, [], []
        total_files = len(self.duplicates)
        for index, record in enumerate(self.duplicates):
            if self.cancel.is_set():
                remaining.extend(self.duplicates[index:])
                break
            source = Path(record["path"])
            try:
                total_bytes = source.stat().st_size
                target = _unique_move_destination(self.destination, source)

                def report(current, total):
                    self.progressChanged.emit({
                        "current": current, "total": total, "path": str(source),
                        "file_index": index + 1, "file_count": total_files,
                    })

                report(0, total_bytes)
                _move_regular_file(source, target, self.cancel, report)
                moved += 1
            except InterruptedError:
                remaining.extend(self.duplicates[index:])
                break
            except (OSError, ValueError) as exc:
                failures.append(f"{source.name}：{exc}")
                remaining.append(record)
        self.completed.emit({
            "worker": self, "moved": moved, "failures": failures,
            "remaining": remaining, "cancelled": self.cancel.is_set(),
            "destination": str(self.destination),
        })


class DictionaryMoveProgressDialog(FramelessDialog):
    """展示后台移动的真实字节进度；取消由 worker 协作完成。"""

    def __init__(self, worker, parent=None):
        super().__init__("移动重复字典", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.worker = worker
        self.set_scaled_size((500, 230), (520, 240))
        self.content_layout.setContentsMargins(20, 14, 20, 8)
        self.content_layout.setSpacing(10)
        self.label = QLabel("正在移动重复字典…", self)
        self.label.setObjectName("settingsSectionTitle")
        self.content_layout.addWidget(self.label)
        self.path_label = QLabel("准备移动文件…", self)
        self.path_label.setObjectName("settingsHint")
        self.path_label.setWordWrap(True)
        self.content_layout.addWidget(self.path_label)
        self.progress = QProgressBar(self)
        self.progress.setObjectName("dictionaryTaskProgressBar")
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        self.content_layout.addWidget(self.progress)
        self.cancel_button = _create_dialog_button("取消", self, "settingsSecondaryButton")
        self.cancel_button.clicked.connect(self.reject)
        self.button_layout.addWidget(self.cancel_button)

    def update_progress(self, payload):
        total = max(0, int(payload.get("total", 0)))
        current = max(0, min(int(payload.get("current", 0)), total))
        percent = None
        if total:
            progress_units = 1000
            self.progress.setRange(0, progress_units)
            self.progress.setValue(min(progress_units, current * progress_units // total))
            percent = current * 100 // total
        else:
            self.progress.setRange(0, 0)
        path = str(payload.get("path", ""))
        suffix = f"  ·  {percent}%" if percent is not None else ""
        self.path_label.setText(
            f"{Path(path).name}  ·  第 {payload.get('file_index', 0)}/{payload.get('file_count', 0)} 个{suffix}")
        self.path_label.setToolTip(path)

    def reject(self):
        if self.worker.cancel.is_set():
            return
        self.worker.cancel.set()
        self.label.setText("正在取消…")
        self.path_label.setText("等待当前文件安全收尾。")
        self.cancel_button.setEnabled(False)

    def closeEvent(self, event):
        self.reject()
        event.ignore()


class DictionaryDuplicateReportDialog(FramelessDialog):
    """导入提交后展示被跳过的重复文件，并可批量移至用户指定目录。"""

    def __init__(self, duplicates, parent=None):
        super().__init__("重复字典处理结果", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self._duplicates = list(duplicates)
        self._move_worker = None
        self._move_dialog = None
        self.set_scaled_size((640, 360), (1000, 520))
        self.description = QLabel("以下是未导入的重复字典，与已导入的字典哈希值完全相同。", self)
        self.description.setObjectName("captureDescription")
        self.description.setWordWrap(True)
        self.description.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.content_layout.setContentsMargins(16, 10, 16, 12)
        self.content_layout.addWidget(self.description)
        self.table = QTreeWidget(self)
        self.table.setObjectName("crackDictionaryList")
        self.table.setColumnCount(4)
        self.table.setHeaderLabels(["重复字典", "重复于", "字节大小", "判断方式"])
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.header().setSectionResizeMode(QHeaderView.Interactive)
        self.table.header().setStretchLastSection(True)
        self.table.setColumnWidth(0, 290)
        self.table.setColumnWidth(1, 290)
        self.table.setColumnWidth(2, 130)
        self.content_layout.addWidget(self.table, 1)
        self.move_button = _create_dialog_button("批量移动重复字典到指定目录", self, "settingsMergeButton")
        self.close_button = _create_dialog_button("关闭", self, "settingsPrimaryButton")
        self.move_button.clicked.connect(self._move_duplicates)
        self.close_button.clicked.connect(self.accept)
        self.button_layout.setSpacing(10)
        self.button_layout.addWidget(self.move_button)
        self.button_layout.addWidget(self.close_button)
        self._reload()

    def _reload(self):
        self.table.clear()
        for record in self._duplicates:
            path = Path(record["path"])
            method = "内容哈希已确认" if record.get("automatic") else "用户确认跳过"
            item = QTreeWidgetItem([str(path), str(record["duplicate_of"]), f"{record['size']:,}", method])
            item.setData(0, Qt.UserRole, str(path))
            for column in range(4):
                item.setToolTip(column, item.text(column))
            self.table.addTopLevelItem(item)
        self.move_button.setEnabled(bool(self._duplicates))

    def _move_duplicates(self):
        if self._move_worker is not None:
            return
        folder = QFileDialog.getExistingDirectory(self.window(), "选择重复字典移动到的目录")
        if not folder:
            return
        worker = DictionaryMoveWorker(self._duplicates, folder)
        dialog = DictionaryMoveProgressDialog(worker, self)
        self._move_worker = worker
        self._move_dialog = dialog
        self.move_button.setEnabled(False)
        self.close_button.setEnabled(False)
        worker.progressChanged.connect(dialog.update_progress)
        worker.completed.connect(self._move_finished)
        dialog.show()
        try:
            worker.start()
        except RuntimeError as exc:
            self._move_worker = None
            self._move_dialog = None
            dialog.hide()
            dialog.deleteLater()
            self._reload()
            self.close_button.setEnabled(True)
            MessageDialog("无法移动重复字典", f"后台移动任务无法启动：{exc}", self).exec()

    def _move_finished(self, result):
        worker = result.get("worker")
        if worker is not self._move_worker:
            return
        if self._move_dialog is not None:
            self._move_dialog.hide()
            self._move_dialog.deleteLater()
            self._move_dialog = None
        self._move_worker = None
        self._duplicates = list(result.get("remaining", ()))
        self._reload()
        self.close_button.setEnabled(True)
        moved = int(result.get("moved", 0))
        failures = list(result.get("failures", ()))
        if failures:
            MessageDialog("部分重复字典未移动",
                          f"已移动 {moved} 个。以下文件未移动：\n" + "\n".join(failures),
                          self).exec()
        elif result.get("cancelled"):
            MessageDialog("移动已取消", f"已移动 {moved} 个，其余文件保持原位置。", self).exec()
        elif moved:
            MessageDialog("重复字典已移动",
                          f"已移动 {moved} 个重复字典到：\n{result.get('destination', '')}",
                          self).exec()

    def reject(self):
        if self._move_worker is not None:
            if self._move_dialog is not None:
                self._move_dialog.reject()
            return
        super().reject()

    def closeEvent(self, event):
        if self._move_worker is not None:
            if self._move_dialog is not None:
                self._move_dialog.reject()
            event.ignore()
            return
        super().closeEvent(event)


class DictionaryDuplicateDialog(FramelessDialog):
    """仅列出未自动确认的候选；返回接受路径集合，关闭或取消不提交任何来源。"""

    def __init__(self, suspects, can_accept, parent=None):
        super().__init__("确认疑似重复字典", parent, inherit_parent_stylesheet=False)
        apply_common_dialog_theme(self, parent)
        self.set_scaled_size((640, 360), (1000, 520))
        self.can_accept = can_accept
        self.accepted_paths = set()
        self.description = QLabel("以下字典与已有字典的字节大小完全相同，但未自动完成内容核对。\n请确认是否重复，再选择导入或跳过。", self)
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
            item = QTreeWidgetItem([path.name, str(candidate["size"]), str(path), "\n".join(dict.fromkeys(d["path"] for d in details))])
            if path.suffix.lower() in ARCHIVE_SUFFIXES:
                item.setText(0, path.name + "（压缩包容器）")
            item.setCheckState(0, Qt.Unchecked)
            item.setData(0, Qt.UserRole, candidate)
            icon = (str(BASE_DIR / "images" / "user_icons" / "icons_software" / "7z.png") if path.suffix.lower() in ARCHIVE_SUFFIXES else ":/icons/images/icons/cil-file.png")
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
        self.checkbox_paint = controller_type(self.table, column=0, can_edit=lambda _index: self.can_accept())

    def _finish(self, mode):
        self.checkbox_paint.cancel()
        if not self.can_accept():
            self.reject()
            return
        self.accepted_paths = {self.table.topLevelItem(row).data(0, Qt.UserRole)["path"] for row in range(self.table.topLevelItemCount()) if mode == "all" or (mode == "selected" and self.table.topLevelItem(row).checkState(0) == Qt.Checked)}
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
