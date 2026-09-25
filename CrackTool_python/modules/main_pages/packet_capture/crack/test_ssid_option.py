"""名称候选的默认值、配置回显和实际 CPU 队列；全部使用临时数据。"""

import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from modules.crack_services.crack_service import CrackService
from modules.crack_services.models import CrackTarget
from modules.crack_services.test_ssid_candidate import hash_line
from .dictionary_settings_page import DictionarySettingsPage


class SsidOptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.manager = CaptureSettingsManager(self.root / "settings.json")
        self.service = CrackService()
        self.service.work_dir = lambda: self.root / "work"
        self.service.configure_state(self.manager)
        self.pages = []

    def tearDown(self):
        self.service.shutdown()
        for page in self.pages:
            page.dispose()
            page.close()
            page.deleteLater()
        self.service.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        self.temporary.cleanup()

    def test_default_checked_toggle_persists_and_busy_disables(self):
        self.assertTrue(self.manager.load()["crack"]["try_ssid_password"])
        page = DictionarySettingsPage(self.service, self.manager.load()["crack"])
        self.pages.append(page)
        page.settingsChanged.connect(lambda: self.manager.save({"crack": page.collect_settings()}))
        self.assertTrue(page.try_ssid_password.isChecked())
        page.try_ssid_password.click()
        saved = self.manager.load()["crack"]
        self.assertFalse(saved["try_ssid_password"])
        rebuilt = DictionarySettingsPage(self.service, saved)
        self.pages.append(rebuilt)
        self.assertFalse(rebuilt.try_ssid_password.isChecked())
        self.service.snapshot = replace(self.service.snapshot, task_state="running")
        rebuilt._apply_busy_state(self.service.snapshot)
        self.assertFalse(rebuilt.try_ssid_password.isEnabled())
        self.service.snapshot = replace(self.service.snapshot, task_state="idle")

    def test_real_queue_uses_each_name_without_selected_dictionary(self):
        targets = []
        for index, name in enumerate((b"FirstName", b"$HEX[61]")):
            path = self.root / f"target-{index}.22000"
            path.write_text(hash_line(name, name), encoding="ascii")
            targets.append(CrackTarget(hash_file=str(path), ssid="masked display", ssid_hex=name.hex(), selected=True))
        self.service.snapshot = replace(self.service.snapshot, targets=tuple(targets))
        settings = {"compute_mode": "cpu", "cpu_threads": 1, "selected_dictionary_presets": [],
                    "dictionaries": [], "auto_open_dir": False, "output_dir": str(self.root / "results")}
        self.assertTrue(self.service.start_async(settings))
        deadline = time.monotonic() + 5
        while self.service.has_activity and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.001)
        self.assertFalse(self.service.has_activity)
        self.assertEqual([t.status for t in self.service.snapshot.targets], ["cracked", "cracked"])
        for target, original in zip(self.service.snapshot.targets, (b"FirstName", b"$HEX[61]")):
            self.assertEqual(target.found_dictionary, "信号名称")
            value = Path(target.result_file).read_text(encoding="utf-8").splitlines()[-1].split("：", 1)[1]
            decoded = bytes.fromhex(value[5:-1]) if value.startswith("$HEX[") else value.encode()
            self.assertEqual(decoded, original)
            self.assertFalse(target.completed_preset_ids)

    def test_invalid_name_without_other_work_rejected_and_false_normalized(self):
        for value in (False, "false", "0"):
            self.assertFalse(self.manager.normalize({"crack": {"try_ssid_password": value}})["crack"]["try_ssid_password"])
        self.service.snapshot = replace(self.service.snapshot, targets=(CrackTarget(ssid="short", selected=True),))
        self.assertFalse(self.service.start_async({"compute_mode": "cpu", "dictionaries": []}))


if __name__ == "__main__":
    unittest.main()
