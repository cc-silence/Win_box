"""Regression checks for per-item download locations."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from modules.download_services.download_paths import software_download_directory, validate_download_location
from modules.update_services.update_package_scanner import UpdatePackageScanner


class DownloadLocationTests(unittest.TestCase):
    def test_paths_and_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "global"
            root.mkdir()
            custom = Path(temp) / "custom"
            custom.mkdir()
            from configparser import ConfigParser
            config = ConfigParser()
            config.read_dict({"download": {"download_dir": str(root)}})
            manager = SimpleNamespace(normalized_download_dir=lambda value: Path(value), load=lambda **kwargs: config)
            node = {"download_location": {"enabled": False}}
            self.assertEqual(software_download_directory(manager, "Example", node=node), root / "Example")
            node["download_location"] = {"enabled": True, "mode": "subdir", "path": "tools/browser"}
            self.assertEqual(software_download_directory(manager, "Example", node=node), root / "tools" / "browser")
            node["download_location"] = {"enabled": True, "mode": "absolute", "path": str(custom)}
            self.assertEqual(software_download_directory(manager, "Example", node=node), custom)
            for value in ("../other", "C:/outside", "/outside", "."):
                with self.subTest(value=value):
                    self.assertTrue(validate_download_location({"enabled": True, "mode": "subdir", "path": value}))
            self.assertTrue(validate_download_location({"enabled": True, "mode": "absolute", "path": "relative"}))
            file = custom / "file"
            file.write_text("x", encoding="utf-8")
            self.assertTrue(validate_download_location({"enabled": True, "mode": "absolute", "path": str(file)}))

    def test_new_download_uses_latest_saved_subdirectory(self):
        from configparser import ConfigParser
        from unittest.mock import MagicMock, patch
        from modules.main_pages.download.download_operations import DownloadOperationsCoordinator
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = ConfigParser()
            config.read_dict({"download": {"download_dir": str(root)}})
            manager = SimpleNamespace(normalized_download_dir=lambda value: Path(value), load=lambda **kwargs: config)
            latest = {"type": "software", "id": "fixture", "name": "Example",
                      "download_location": {"enabled": True, "mode": "subdir", "path": "browser/extensions"}}
            page = MagicMock()
            page.download_manager = manager
            page.software_manager.load.return_value = {"items": [latest]}
            page._check_results = {"fixture": {"download_url": "https://example.invalid/file", "filename": "file.xpi"}}
            page._download_tasks = {}
            page.download_service.is_ready = True
            page.download_service.download.return_value = SimpleNamespace(gid="gid")
            page.state_manager.load.return_value = {}
            row = {"id": "fixture", "node": {"type": "software", "id": "fixture", "name": "Example"}}
            coordinator = DownloadOperationsCoordinator(page)
            coordinator._report_stale_download_source_reset = MagicMock()
            coordinator._aria2_proxy_options = MagicMock(return_value={})
            with patch("modules.main_pages.download.download_operations.active_network_channel", return_value=SimpleNamespace(name="direct")):
                coordinator._do_download("fixture", row)
            expected = root / "browser" / "extensions"
            self.assertTrue(expected.is_dir())
            self.assertEqual(page.download_service.download.call_args.kwargs["save_dir"], expected)

    def test_new_multi_file_batch_creates_latest_subdirectory(self):
        from configparser import ConfigParser
        from unittest.mock import MagicMock, patch
        from modules.main_pages.download.download_operations import DownloadOperationsCoordinator
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = ConfigParser()
            config.read_dict({"download": {"download_dir": str(root)}})
            manager = SimpleNamespace(normalized_download_dir=lambda value: Path(value), load=lambda **kwargs: config)
            latest = {"type": "software", "id": "fixture", "name": "Example",
                      "download_location": {"enabled": True, "mode": "subdir", "path": "browser/extensions"}}
            downloads = [{"name": "a", "url": "https://example.invalid/a", "filename": "a.xpi"},
                         {"name": "b", "url": "https://example.invalid/b", "filename": "b.xpi"}]
            page = MagicMock()
            page.download_manager = manager
            page.software_manager.load.return_value = {"items": [latest]}
            page._check_results = {"fixture": {"downloads": downloads}}
            page.download_service.is_ready = True
            row = {"id": "fixture", "node": {"type": "software", "id": "fixture", "name": "Example"}}
            coordinator = DownloadOperationsCoordinator(page)
            coordinator._start_multi_download_file = MagicMock()
            with patch("modules.main_pages.download.download_operations.selected_multi_downloads", return_value=downloads):
                coordinator._do_download("fixture", row)
            self.assertTrue((root / "browser" / "extensions").is_dir())
            coordinator._start_multi_download_file.assert_called_once_with("fixture", row)

    def test_update_scanner_uses_same_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "global"
            custom = Path(temp) / "custom"
            root.mkdir()
            custom.mkdir()
            (custom / "package.exe").write_bytes(b"fixture")
            node = {"type": "software", "id": "fixture", "name": "Example", "enabled": True,
                    "download_location": {"enabled": True, "mode": "absolute", "path": str(custom)},
                    "update": {"strategy": "download_only"}}
            from configparser import ConfigParser
            config = ConfigParser()
            config.read_dict({"download": {"download_dir": str(root)}})
            dm = SimpleNamespace(normalized_download_dir=lambda value: Path(value), load=lambda **kwargs: config)
            sm = SimpleNamespace(load=lambda: {"items": [node]}, normalize_update_config=lambda value: value)
            settings = SimpleNamespace(package_extensions=lambda: [".exe"], default_position_id=lambda: "host")
            scanner = UpdatePackageScanner(dm, sm, settings)
            records = scanner.scan()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].directory, software_download_directory(dm, "Example", node=node))
            self.assertEqual(records[0].package_path, custom / "package.exe")


if __name__ == "__main__":
    unittest.main()
