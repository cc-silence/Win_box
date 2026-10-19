"""Custom cleanup regression: all writes and deletes are isolated fixtures."""
import dataclasses
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QVBoxLayout
from modules import resources_rc
from modules.config_services.config_store import ConfigPair
from modules.cleanup_services.custom_paths import CustomCleanupPaths, validate_directory
from modules.cleanup_services.catalog import SPECS, FileRule, load_rules
from modules.cleanup_services.engine import CleanupEngine
from modules.cleanup_services.controller import CleanupController
from modules.config_manager import BASE_DIR, resolve_portable_path
from modules.main_pages.custom_cleanup_paths_dialog import CustomCleanupPathsDialog
from modules.main_pages.system_cleanup_page import SystemCleanupPage
from modules.ui_scale_manager import UiScaleManager


class CustomPathsTests(unittest.TestCase):
    """校验自定义目录授权边界、配置往返与取消行为，不清理真实用户目录。"""
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        UiScaleManager().apply_application_font(cls.app)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="winbox-custom-cleanup-test-")
        self.root = Path(self.temp.name)
        self.a = self.root / "cache-a"
        self.b = self.root / "cache-b"
        self.a.mkdir()
        self.b.mkdir()
        self.manager = CustomCleanupPaths(ConfigPair(self.root / "primary/paths.json",
                                                     self.root / "mirror/paths.json"))
        self.spec = next(s for s in SPECS if s.key == "custom_paths")

    def tearDown(self):
        self.app.processEvents()
        self.temp.cleanup()

    def test_config_roundtrip_selection_and_no_implicit_paths(self):
        self.assertEqual(self.manager.load(), [])
        self.manager.save([{"path": str(self.a), "enabled": True},
                           {"path": str(self.b), "enabled": False}])
        other = CustomCleanupPaths(self.manager.pair)
        value = other.load()
        self.assertEqual([v["enabled"] for v in value], [True, False])
        self.assertEqual(resolve_portable_path(value[0]["path"]), self.a)
        self.assertEqual(other.active_paths(), (self.a,))
        self.assertTrue(self.manager.pair.primary.is_file())
        self.assertTrue(self.manager.pair.mirror.is_file())

    def test_dangerous_roots_links_and_overlap_refused(self):
        bad = [str(Path(self.a.anchor)), str(Path.home()), str(BASE_DIR),
               str(BASE_DIR.parent), str(Path.home() / "Videos"),
               str(Path.home() / ".ssh/subdir"), "relative/cache", "//server/share/cache",
               str(self.a / "*"), str(self.a) + ":stream"]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_directory(value)
        with self.assertRaises(ValueError):
            self.manager.save([{"path": str(self.a), "enabled": True},
                               {"path": str(self.a / "nested"), "enabled": False}])
        with self.assertRaises(ValueError):
            self.manager.save([{"path": str(self.root / "missing"), "enabled": True}])
        original = os.lstat
        def linked(path):
            if Path(path) == self.a:
                info = original(path)
                return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
            return original(path)
        with patch("modules.cleanup_services.custom_paths.os.lstat", side_effect=linked):
            with self.assertRaises(ValueError):
                validate_directory(self.a)
        self.assertFalse(self.manager.pair.primary.exists())

    def test_cache_below_personal_library_only_explicit_subdirectory_cleaned(self):
        videos = self.root / "Videos"
        cache = videos / "CacheClip"
        cache.mkdir(parents=True)
        stale = cache / "nested/new-cache.bin"
        stale.parent.mkdir()
        stale.write_bytes(b"cached payload")
        movie = videos / "keep-video.mp4"
        movie.write_bytes(b"personal video")
        builtin = next(s for s in SPECS if s.key == "sp_download_cache")
        rules = {self.spec.key: (FileRule(str(cache), ("*",), True),),
                 builtin.key: (FileRule(str(cache), ("*",), True),)}
        engine = CleanupEngine(rules, {}, protected=(videos,), custom_roots=(cache,))
        try:
            with patch("modules.cleanup_services.engine.SPECS", (self.spec, builtin)):
                stats = engine.scan(Event(), lambda _: None)
                self.assertEqual(stats[self.spec.key]["count"], 1)
                self.assertEqual(stats[builtin.key]["count"], 0)
                result = engine.clean((self.spec.key,), Event(), lambda _: None)
            self.assertEqual(result["count"], 1)
            self.assertFalse(stale.exists())
            self.assertTrue(cache.is_dir())
            self.assertEqual(movie.read_bytes(), b"personal video")
        finally:
            engine.close()

    def test_external_config_change_invalidates_clean_without_deletion(self):
        self.manager.save([{"path": str(self.a), "enabled": True}])
        controller = CleanupController(custom_paths_manager=self.manager)
        controller._custom_snapshot = self.manager.load()
        controller.engine = MagicMock(complete=True)
        self.manager.save([{"path": str(self.b), "enabled": True}])
        try:
            with patch.object(controller, "_start", side_effect=lambda operation: operation(Event(), lambda _: None)):
                with self.assertRaises(ValueError):
                    controller.clean((self.spec.key,))
            controller.engine.clean.assert_not_called()
            self.assertFalse(controller.engine.complete)
        finally:
            controller.dispose()

    def test_dialog_cancel_save_restore_checkboxes_and_duplicate_rejection(self):
        page = SystemCleanupPage(controller=CleanupController(custom_paths_manager=self.manager))
        first = CustomCleanupPathsDialog(self.manager, page)
        first.input.setText(str(self.a))
        first.add_input()
        self.assertEqual(first.table.rowCount(), 1)
        first.input.setText(str(self.a))
        first.add_input()
        self.assertEqual(first.table.rowCount(), 1)
        self.assertTrue(first.error.text())
        first.reject()
        self.assertEqual(self.manager.load(), [])
        first.deleteLater()
        second = CustomCleanupPathsDialog(self.manager, page)
        for path in (self.a, self.b):
            second.input.setText(str(path))
            second.add_input()
        second.table.item(1, 0).setCheckState(Qt.Unchecked)
        second.accept()
        self.assertEqual(second.result(), QDialog.Accepted)
        second.deleteLater()
        third = CustomCleanupPathsDialog(self.manager, page)
        self.assertEqual(third.table.rowCount(), 2)
        self.assertEqual(third.table.item(1, 0).checkState(), Qt.Unchecked)
        third.table.selectRow(0)
        third.remove_selected()
        self.assertEqual(third.table.rowCount(), 1)
        third.reject()
        self.assertEqual(len(self.manager.load()), 2)
        third.deleteLater()
        page.controller.dispose()
        page.deleteLater()

    def test_page_save_requires_new_scan_and_cancel_keeps_snapshot(self):
        controller = CleanupController(custom_paths_manager=self.manager)
        page = SystemCleanupPage(controller=controller)
        controller.engine = MagicMock(complete=True)
        previous = controller.engine
        page.scanned = True
        dialog = MagicMock(saved_entries=[{"path": str(self.a), "enabled": True}])
        try:
            dialog.exec.return_value = QDialog.Rejected
            with patch("modules.main_pages.custom_cleanup_paths_dialog.CustomCleanupPathsDialog", return_value=dialog):
                page.edit_custom_paths()
            self.assertIs(controller.engine, previous)
            previous.close.assert_not_called()
            dialog.exec.return_value = QDialog.Accepted
            with patch("modules.main_pages.custom_cleanup_paths_dialog.CustomCleanupPathsDialog", return_value=dialog):
                page.edit_custom_paths()
            previous.close.assert_called_once()
            self.assertIsNone(controller.engine)
            self.assertFalse(page.scanned)
            self.assertFalse(page.clean_button.isEnabled())
            row = next(i for i, s in enumerate(SPECS) if s.key == self.spec.key)
            self.assertEqual(page.table.items[self.spec.key].checkState(0), Qt.Checked)
        finally:
            controller.dispose()
            page.deleteLater()

    def test_rdp_bitmap_rules_preserve_connections_and_credentials(self):
        spec = next(s for s in SPECS if s.key == "rdp_cache")
        folder = self.root / "Microsoft/Terminal Server Client/Cache"
        folder.mkdir(parents=True)
        expected = [folder / "Cache0000.bin", folder / "bcache24.bmc"]
        keep = [folder / "connections.rdp", folder / "credentials.bin",
                folder / "nested/Cache0001.bin"]
        for path in expected + keep:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        rules = {spec.key: load_rules(BASE_DIR / "bin/cleanup")[spec.key]}
        engine = CleanupEngine(rules, {"LocalAppData": str(self.root)})
        try:
            with patch("modules.cleanup_services.engine.SPECS", (spec,)):
                self.assertEqual(engine.scan(Event(), lambda _: None)[spec.key]["count"], 2)
                self.assertEqual(engine.clean((spec.key,), Event(), lambda _: None)["count"], 2)
            self.assertFalse(any(p.exists() for p in expected))
            self.assertTrue(all(p.exists() for p in keep))
        finally:
            engine.close()

    def test_system_items_use_adapter_and_broom_has_both_theme_colors(self):
        from modules.desktop_shell.cleanup_feature import CleanupFeature
        from modules.icon_utils import get_theme_icon
        for key in ("internet_temp", "downloaded_programs", "delivery_cache"):
            self.assertEqual(next(s for s in SPECS if s.key == key).kind, "system")
        menu = QFrame()
        layout = QVBoxLayout(menu)
        window = SimpleNamespace(ui=SimpleNamespace(topMenu=menu, verticalLayout_8=layout),
                                 _sidebar_icon_specs={})
        feature = CleanupFeature(window)
        path = window._sidebar_icon_specs["btn_system_cleanup"][0]
        self.assertEqual(Path(path).name, "broom_5182.png")
        for light in (False, True):
            icon = get_theme_icon(path, light, dark_color=feature.button.property("_sidebarDarkIconColor"))
            image = icon.pixmap(24, 24).toImage()
            values = [image.pixelColor(x, y).red() for x in range(image.width())
                      for y in range(image.height()) if image.pixelColor(x, y).alpha() > 128]
            self.assertTrue(values)
            mean = sum(values) / len(values)
            self.assertGreater(mean, 180) if not light else self.assertLess(mean, 130)
        menu.deleteLater()


if __name__ == "__main__":
    unittest.main()
