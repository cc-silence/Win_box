"""就地安装的离线验收：纯资源免重启、涉及主程序拒绝替换。"""
import tempfile
import unittest
from pathlib import Path

from modules.app_update_services.catalog import BASELINE
from modules.app_update_services.inplace import InplaceInstall
from modules.app_update_services.test_incremental import entry
from modules.app_update_services.transaction import atomic_json


class InplaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.script = self.root / "user_scripts/setting/script.bat"
        self.script.parent.mkdir(parents=True)
        self.script.write_bytes(b"old script")
        self.catalog = {
            "version": "2.3.1",
            "resource_revision": 1,
            "files": [entry("user_scripts/setting/script.bat", b"new script")],
            "retired": [], "migrations": [],
        }
        atomic_json(self.root / BASELINE, {
            "version": "2.3.1", "resource_revision": 0,
            "files": [entry("user_scripts/setting/script.bat", b"old script")],
        })
        self.stage = self.root / ".winbox-update" / ("c" * 64)
        self.stage.mkdir(parents=True)

    def _stage(self, path, body):
        item = entry(path, body)
        (self.stage / (item["sha256"] + ".file")).write_bytes(body)
        return item

    def _run(self):
        worker = InplaceInstall(self.root, self.stage, self.catalog)
        seen = {}
        worker.result.connect(lambda payload: seen.setdefault("result", payload))
        worker.failed.connect(lambda message: seen.setdefault("failed", message))
        worker.cancelled.connect(lambda: seen.setdefault("cancelled", True))
        worker.run()
        return seen

    def test_resource_update_is_applied_in_place(self):
        self._stage("user_scripts/setting/script.bat", b"new script")
        seen = self._run()
        self.assertEqual(seen["result"]["status"], "applied")
        self.assertEqual(self.script.read_bytes(), b"new script")
        baseline = (self.root / BASELINE).read_text(encoding="utf-8")
        self.assertIn(entry("user_scripts/setting/script.bat", b"new script")["sha256"], baseline)

    def test_occupied_program_file_is_refused_before_replace(self):
        program = self.root / "WinBox.exe"
        program.write_bytes(b"old program")
        program_item = self._stage("WinBox.exe", b"new program")
        self._stage("user_scripts/setting/script.bat", b"new script")
        self.catalog["files"].append(program_item)
        seen = self._run()
        self.assertIn("requires restarting WinBox", seen["failed"])
        self.assertEqual(program.read_bytes(), b"old program")
        self.assertEqual(self.script.read_bytes(), b"old script")

    def test_cancel_before_start_leaves_files_untouched(self):
        self._stage("user_scripts/setting/script.bat", b"new script")
        worker = InplaceInstall(self.root, self.stage, self.catalog)
        seen = {}
        worker.cancelled.connect(lambda: seen.setdefault("cancelled", True))
        worker.cancel()
        worker.run()
        self.assertTrue(seen["cancelled"])
        self.assertEqual(self.script.read_bytes(), b"old script")


if __name__ == "__main__":
    unittest.main()
