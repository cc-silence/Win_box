"""Release config contract, tested without building or reading user config."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from modules.config_services import capture_settings_manager as settings_module


class ReleaseConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="release-config-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.primary = self.root / "user"
        self.mirror = self.root / "package/config"
        for mock in (patch.object(settings_module, "CONFIG_DIR", self.mirror),
                     patch.object(settings_module, "user_config_dir", return_value=self.primary)):
            mock.start()
            self.addCleanup(mock.stop)
        self.manager = settings_module.CaptureSettingsManager()

    def test_missing_config_created_with_checked_filter_defaults(self):
        settings = self.manager.load()
        tools = settings["crack"]["wordlist_tools"]
        self.assertTrue(tools["filter_length"])
        self.assertTrue(tools["filter_chinese"])
        self.manager.save(settings)
        for base in (self.primary, self.mirror):
            self.assertTrue((base / "tasks/crack_settings.json").is_file())
        self.assertTrue((self.mirror / "tasks/crack_ui.json").is_file())

    def test_existing_unchecked_custom_settings_survive_restart(self):
        settings = self.manager.load()
        tools = settings["crack"]["wordlist_tools"]
        tools.update(filter_length=False, filter_chinese=False, min_length=10, max_length=20)
        self.manager.save(settings)
        before = (self.primary / "tasks/crack_settings.json").read_bytes()
        restarted = settings_module.CaptureSettingsManager()
        settings = restarted.load()
        tools = settings["crack"]["wordlist_tools"]
        self.assertFalse(tools["filter_length"])
        self.assertFalse(tools["filter_chinese"])
        self.assertEqual((tools["min_length"], tools["max_length"]), (10, 20))
        restarted.save(settings)
        self.assertEqual((self.primary / "tasks/crack_settings.json").read_bytes(), before)

    def test_existing_user_config_rebuilds_missing_software_mirror(self):
        settings = self.manager.load()
        settings["crack"]["workload"] = 1
        self.manager.save(settings)
        (self.mirror / "tasks/crack_settings.json").unlink()
        restarted = settings_module.CaptureSettingsManager()
        loaded = restarted.load()
        self.assertEqual(loaded["crack"]["workload"], 1)
        restarted.save(loaded)
        self.assertTrue((self.mirror / "tasks/crack_settings.json").is_file())
        self.assertEqual(settings_module.CaptureSettingsManager().load()["crack"]["workload"], 1)

    def test_release_rejects_config_without_deleting_it(self):
        scripts = Path(__file__).resolve().parent / "scripts"
        with patch.object(sys, "path", [str(scripts), *sys.path]):
            spec = importlib.util.spec_from_file_location("release_config_under_test", scripts / "build_release.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        package = self.root / "clean-package"
        package.mkdir()
        module.verify_no_user_config(package)
        for relative in ("config", "resources/config"):
            directory = package / relative
            directory.mkdir(parents=True)
            marker = directory / "custom.json"
            marker.write_text("{}", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                module.verify_no_user_config(package)
            self.assertEqual(marker.read_text(encoding="utf-8"), "{}")
            marker.unlink()
            directory.rmdir()


if __name__ == "__main__":
    unittest.main()
