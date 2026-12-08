"""更新和清理页资源回归；只用模拟控制器与隔离日志，不更新或删除用户文件。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc
from pathlib import Path
import random
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import weakref

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QFrame, QMenu, QTableWidget
from shiboken6 import isValid

from modules import resources_rc
from modules.main_pages.cleanup_tree import CleanupTree
from modules.main_pages.custom_cleanup_paths_dialog import CustomCleanupPathsDialog
from modules.main_pages.system_cleanup_page import SystemCleanupPage
from modules.main_pages.update_log_tail import last_nonempty_log_line
from modules.main_pages.update_package_cell_factory import install_update_package_cells
from modules.ui_scale_manager import UiScaleManager

TEMP_ROOT = Path(os.environ["LOCALAPPDATA"]) / "Temp/opencode"


class MockCleanupController(QObject):
    """只提供界面信号和忙碌状态；禁止进入真实清理线路。"""
    progress = Signal(object)
    finished = Signal(object)
    activityChanged = Signal()

    def __init__(self):
        super().__init__()
        self.active = False

    def cancel(self):
        self.active = False
        self.activityChanged.emit()


class UpdateLogTailTests(unittest.TestCase):
    """末行行为与原整份读取一致，覆盖截断、长行、空白和 UTF-8 分块。"""
    def test_tail_matches_full_read_and_does_not_cache_replaced_log(self):
        randomizer = random.Random(305)
        cases = [b"", b"\n\r\n \t", "前一行\r\n最后一行".encode("utf-8"),
                 b"old\n" + b"x" * 30000, b"old\n" + b" \n" * 20000,
                 b"old\n\xffbroken\n", "old\n结束\u2028最后\n".encode("utf-8")]
        for _ in range(30):
            lines = ["空白" + "中" * randomizer.randrange(12000), "最后一行" * randomizer.randrange(1, 20)]
            cases.append(("\r\n".join(lines) + "\n \t\n" * randomizer.randrange(5)).encode("utf-8"))
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT, prefix="update-log-test-") as temp:
            path = Path(temp) / "fixture.log"
            for data in cases:
                path.write_bytes(data)
                expected = [line.strip() for line in data.decode("utf-8", errors="replace").splitlines() if line.strip()]
                self.assertEqual(last_nonempty_log_line(path), expected[-1] if expected else "")
            with path.open("ab") as stream:
                stream.write("新进度".encode("utf-8"))
            self.assertEqual(last_nonempty_log_line(path), "新进度")
            path.write_bytes(b"replacement\n")
            self.assertEqual(last_nonempty_log_line(path), "replacement")
            with self.assertRaises(OSError):
                last_nonempty_log_line(Path(temp) / "missing.log")

    def test_normal_tail_reads_one_bounded_block_and_closes_handle(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT, prefix="update-log-test-") as temp:
            path = Path(temp) / "fixture.log"
            path.write_bytes(b"old\n" * 500000 + "最后一行\n".encode("utf-8"))
            original_open = Path.open
            streams = []
            sizes = []
            def tracked_open(target, *args, **kwargs):
                stream = original_open(target, *args, **kwargs)
                streams.append(stream)
                original_read = stream.read
                def read(size=-1):
                    sizes.append(size)
                    return original_read(size)
                stream.read = read
                return stream
            with patch.object(Path, "open", tracked_open):
                self.assertEqual(last_nonempty_log_line(path), "最后一行")
            self.assertEqual(sizes, [8192])
            self.assertTrue(all(stream.closed for stream in streams))


class PageLifetimeTests(unittest.TestCase):
    """离屏验证重复勾选、刷新、主题和缩放，不扫描真实目录。"""
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def flush(self):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def dispose(self, widget):
        widget.deleteLater()
        self.flush()

    def test_repeated_editable_state_does_not_emit_model_changes(self):
        tree = CleanupTree()
        self.addCleanup(self.dispose, tree)
        changed = Mock()
        tree.model().dataChanged.connect(changed)
        for _ in range(20):
            tree.set_editable(True)
        changed.assert_not_called()
        tree.set_editable(False)
        self.assertTrue(changed.called)
        changed.reset_mock()
        for _ in range(20):
            tree.set_editable(False)
        changed.assert_not_called()
        self.assertTrue(tree.isEnabled())
        self.assertFalse(tree.root.flags() & Qt.ItemIsUserCheckable)
        tree.set_editable(True)
        tree.select_all(True)
        self.assertEqual(set(tree.checked_keys()), set(tree.items))
        tree.items["edge"].setCheckState(0, Qt.Unchecked)
        self.assertEqual(tree.root.checkState(0), Qt.PartiallyChecked)

    def test_stats_changes_do_not_rescan_selection_or_reenable_busy_tree(self):
        controller = MockCleanupController()
        page = SystemCleanupPage(controller=controller)
        self.addCleanup(self.dispose, page)
        with patch.object(page, "_sync_buttons") as sync:
            page.table.items["edge"].setText(3, "new stats")
            sync.assert_not_called()
            page.table.items["edge"].setCheckState(0, Qt.Unchecked)
            self.assertTrue(sync.called)
        controller.active = True
        controller.activityChanged.emit()
        self.assertFalse(page.scan_button.isEnabled())
        self.assertFalse(page.table.root.flags() & Qt.ItemIsUserCheckable)
        controller.active = False
        controller.activityChanged.emit()
        self.assertTrue(page.scan_button.isEnabled())
        page.table.select_all(False)
        page.scanned = True
        page._selection_changed()
        self.assertFalse(page.clean_button.isEnabled())

    def test_cleanup_theme_scale_and_repeat_open_close(self):
        for light in (False, True):
            for scale in (100, 175):
                page = SystemCleanupPage(controller=MockCleanupController(),
                                         light_theme=light, scale_manager=UiScaleManager(scale))
                page.resize(550, 340)
                page.show()
                self.app.processEvents()
                qss = page.styleSheet()
                page.apply_scale()
                self.assertEqual(page.styleSheet(), qss)
                self.assertEqual(page.bar.height(), page.scale_manager.px(6))
                manager = SimpleNamespace(load=lambda: [])
                dialog = CustomCleanupPathsDialog(manager, page)
                self.assertEqual(dialog.entries(), [])
                dialog.reject()
                self.dispose(dialog)
                self.assertFalse(isValid(dialog))
                self.dispose(page)
                self.assertFalse(isValid(page))

    def test_multi_package_menus_release_rows_on_refresh(self):
        owner = QFrame()
        owner.light_theme = False
        owner._install_status_cell = Mock()
        self.addCleanup(self.dispose, owner)
        references = []
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT, prefix="update-menu-test-") as temp:
            packages = [Path(temp) / name for name in ("one.zip", "two.zip")]
            for package in packages:
                package.write_bytes(b"fixture")
            for _ in range(8):
                table = QTableWidget(1, 4, owner)
                row = dict(table=table, row=0, package_count=2, packages=packages,
                           package_path=str(packages[0]), status="failed")
                marker = QObject()
                row["marker"] = marker
                marker_ref = weakref.ref(marker)
                install_update_package_cells(owner, row)
                menu = table.findChild(QMenu)
                self.assertIsNotNone(menu)
                references.append(menu)
                for light in (False, True):
                    owner.light_theme = light
                    menu.aboutToShow.emit()
                    self.assertTrue(menu.styleSheet())
                menu.actions()[1].trigger()
                self.assertEqual(row["package_path"], str(packages[1]))
                self.assertEqual(row["status"], "ready")
                self.dispose(table)
                self.assertFalse(isValid(menu))
                owner._install_status_cell.reset_mock()
                del row, marker
                gc.collect()
                self.assertIsNone(marker_ref())
            self.assertEqual(owner.findChildren(QMenu), [])


if __name__ == "__main__":
    unittest.main()
