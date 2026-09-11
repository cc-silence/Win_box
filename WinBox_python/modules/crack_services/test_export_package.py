"""导出包纯逻辑验证；只读写临时目录，不启动外部程序。"""

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from modules.crack_services.export_package import available_formats, export_targets
from modules.crack_services.models import CrackTarget

from .test_input_regressions import synthetic_capture


def _target(**overrides):
    data = {"hash_file": "", "source": "", "mode": "22000",
            "ssid": "fixture", "bssid": "02:11:22:33:44:55"}
    data.update(overrides)
    return CrackTarget(**data)


class ExportPackageTests(unittest.TestCase):
    """核验格式可用性矩阵、落盘命名与失败隔离。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / "out"

    def test_format_matrix_for_typical_targets(self):
        caps = self.root / "a.cap"
        caps.write_bytes(b"cap")
        hashes = self.root / "a.22000"
        hashes.write_text("WPA*02*00\n", encoding="ascii")
        full = _target(hash_file=str(hashes), source=str(caps))
        rows = dict((fmt, (enabled, reason)) for fmt, _label, enabled, reason in available_formats(full))
        self.assertTrue(rows["22000"][0])
        self.assertTrue(rows["hccapx"][0])
        self.assertTrue(rows["source"][0])
        lonely = _target(hash_file=str(hashes), source=str(self.root / "gone.cap"))
        rows = dict((fmt, (enabled, reason)) for fmt, _label, enabled, reason in available_formats(lonely))
        self.assertTrue(rows["22000"][0])
        self.assertFalse(rows["hccapx"][0])
        self.assertIn("原始文件缺失", rows["hccapx"][1])
        self.assertFalse(rows["source"][0])
        naked = _target(hash_file=str(hashes), source=str(caps))
        naked = naked.__class__(**{**naked.__dict__, "ssid": "", "bssid": ""})
        rows = dict((fmt, (enabled, reason)) for fmt, _label, enabled, reason in available_formats(naked))
        self.assertFalse(rows["hccapx"][0])
        self.assertIn("M1+M2", rows["hccapx"][1])

    def test_export_22000_copy_and_unique_naming(self):
        hashes = self.root / "a.22000"
        hashes.write_text("WPA*02*00\n", encoding="ascii")
        target = _target(hash_file=str(hashes), source=str(self.root / "a.cap"))
        exported, notes = export_targets([target, target], "22000", str(self.out))
        self.assertEqual(len(exported), 2)
        self.assertNotEqual(exported[0], exported[1])
        self.assertTrue(exported[1].endswith("__2.22000"))
        self.assertEqual(Path(exported[0]).read_text(encoding="ascii"), "WPA*02*00\n")
        self.assertEqual(len(notes), 2)

    def test_export_source_and_hccapx_original_copies(self):
        original = self.root / "origin.hccapx"
        original.write_bytes(b"\x00" * 393)
        hashes = self.root / "a.22000"
        hashes.write_text("WPA*02*00\n", encoding="ascii")
        target = _target(hash_file=str(hashes), source=str(original))
        exported, _notes = export_targets([target], "hccapx", str(self.out))
        self.assertEqual(Path(exported[0]).read_bytes(), b"\x00" * 393)
        exported, _notes = export_targets([target], "source", str(self.out))
        self.assertEqual(Path(exported[0]).read_bytes(), b"\x00" * 393)

    def test_export_hccapx_reconvert_from_capture(self):
        pcap, _packets, ssid, _password = synthetic_capture()
        caps = self.root / "capture.cap"
        caps.write_bytes(pcap)
        hashes = self.root / "a.22000"
        hashes.write_text("WPA*02*00\n", encoding="ascii")
        target = _target(hash_file=str(hashes), source=str(caps),
                         ssid=ssid.decode(), bssid="02:11:22:33:44:55")
        exported, notes = export_targets([target], "hccapx", str(self.out))
        self.assertEqual(len(exported), 1, notes)
        raw = Path(exported[0]).read_bytes()
        self.assertEqual(len(raw), 393)
        self.assertEqual(raw[:4], b"HCPX")

    def test_export_reconvert_failure_is_reported_not_raised(self):
        caps = self.root / "pmkid.cap"
        caps.write_bytes(b"no handshake here")
        hashes = self.root / "a.22000"
        hashes.write_text("WPA*02*00\n", encoding="ascii")
        target = _target(hash_file=str(hashes), source=str(caps),
                         ssid="fixture", bssid="02:11:22:33:44:55")
        exported, notes = export_targets([target], "hccapx", str(self.out))
        self.assertEqual(exported, ())
        self.assertEqual(len(notes), 1)

    def test_export_missing_files_never_crash(self):
        target = _target(hash_file=str(self.root / "gone.22000"),
                         source=str(self.root / "gone.cap"))
        for fmt in ("22000", "hccapx", "source", "bogus"):
            exported, notes = export_targets([target], fmt, str(self.out))
            self.assertEqual(exported, ())
            self.assertEqual(len(notes), 1)

    def test_export_creates_missing_directory(self):
        hashes = self.root / "a.22000"
        hashes.write_text("WPA*02*00\n", encoding="ascii")
        target = _target(hash_file=str(hashes))
        deep = self.root / "deep" / "nested"
        exported, _notes = export_targets([target], "22000", str(deep))
        self.assertTrue(Path(exported[0]).is_file())

    def test_export_dialog_reflects_availability(self):
        from PySide6.QtWidgets import QApplication

        from modules.main_pages.packet_capture.crack.export_dialog import ExportPackageDialog

        app = QApplication.instance() or QApplication([])
        hashes = self.root / "a.22000"
        hashes.write_text("WPA*02*00\n", encoding="ascii")
        full = _target(hash_file=str(hashes), source=str(self.root / "a.cap"))
        (self.root / "a.cap").write_bytes(b"cap")
        dialog = ExportPackageDialog(
            [full, _target(hash_file=str(hashes))], str(self.out))
        try:
            labels = [dialog.content_layout.itemAt(index).widget().text()
                      for index in range(dialog.content_layout.count())
                      if hasattr(dialog.content_layout.itemAt(index).widget(), "text")]
            self.assertIn("输出目录", labels)
            buttons = [button.text() for button in dialog.findChildren(object)
                       if type(button).__name__ == "QPushButton"]
            self.assertIn("浏览…", buttons)
            states = {fmt: radio.isEnabled() for fmt, radio in dialog._radios.items()}
            self.assertTrue(states["22000"])
            self.assertFalse(states["hccapx"])
            self.assertFalse(states["source"])
            self.assertIsNone(dialog.result())
            dialog._radios["22000"].setChecked(True)
            dialog.dir_edit.setText(str(self.out))
            dialog._confirm()
            self.assertEqual(dialog.result(), ("22000", str(self.out)))
        finally:
            dialog.close()
            dialog.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
