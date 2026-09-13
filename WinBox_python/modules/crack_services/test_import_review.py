"""导入复查的合成边界回归，不操作用户数据。"""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from . import test_format_intake as fixtures, test_unverified_import as uncertain
from .hash_import import import_handshake_files, prepare_cap_ssids
from .capture_import_warning import CaptureImportWarning
from modules.capture_services.openwrt import result_converter as converter


class ImportReviewTests(unittest.TestCase):
    setUp = fixtures.FormatIntakeTests.setUp
    management = fixtures.FormatIntakeTests.management
    write_capture = fixtures.FormatIntakeTests.write_capture
    sample = uncertain.UnverifiedImportTests.sample

    def test_utf8_bom_hash_file_is_accepted(self):
        path = self.root / "bom.22000"
        path.write_text("WPA*01*" + "12" * 16 + "*021122334455*0266778899aa*74657374***\n", encoding="utf-8-sig")
        result = import_handshake_files((path,), self.root / "work", "")
        self.assertEqual(len(result.targets), 1, result.notes)
        self.assertTrue(Path(result.targets[0].hash_file).read_bytes().startswith(b"WPA*"))

    def test_import_recovers_repaired_state_store_and_reports_busy(self):
        from .crack_service import CrackService
        service = CrackService()
        service._state_error = "fixture permission failure"
        service._state_store = SimpleNamespace(save=Mock())
        service._start_background = Mock(return_value=True)
        messages = []
        service.messageGenerated.connect(lambda text, level: messages.append((text, level)))
        try:
            self.assertTrue(service.prepare_import_async(("fixture.cap",), {}))
            service._state_store.save.assert_called_once()
            self.assertFalse(service._state_error)
            service._background_job = object()
            self.assertFalse(service.prepare_import_async(("fixture.cap",), {}))
            self.assertTrue(messages)
        finally:
            service._background_job = None
            service.deleteLater()

    def test_bad_hccapx_record_does_not_discard_good_record(self):
        path = self.write_capture("valid.cap", [self.management(8)])
        output = converter.write_hccapx(path, self.ssid.decode(), "", self.root / "mixed.hccapx")
        good = Path(output).read_bytes()
        bad = bytearray(good)
        bad[137 + 1] = 0
        Path(output).write_bytes(good + bad)
        result = import_handshake_files((output,), self.root / "work", "")
        self.assertEqual(len(result.targets), 1, result.notes)
        self.assertIn("无效", result.targets[0].note)

    def test_uncertain_conflicting_name_can_be_manually_confirmed(self):
        path = self.sample()
        self.write_capture(path.name, [self.management(8), self.management(0, name=b"conflicting")])
        names, diagnostics = prepare_cap_ssids((path,))
        self.assertEqual(names[str(path)], "")
        self.assertIsInstance(diagnostics[str(path)], CaptureImportWarning)
        result = import_handshake_files((path,), self.root / "work", "", {str(path): self.ssid.decode()},
                                       unverified_captures=diagnostics)
        self.assertEqual(len(result.targets), 1, result.notes)

    def test_uncertain_second_network_never_borrows_first_name(self):
        path = self.sample()
        other = bytes.fromhex("021122334466")
        self.frames += [frame.replace(self.ap, other) for frame in self.frames]
        self.write_capture(path.name, [self.management(8)])
        names, diagnostics = prepare_cap_ssids((path,))
        result = import_handshake_files((path,), self.root / "work", "", names, unverified_captures=diagnostics)
        self.assertEqual(len(result.targets), 1, result.notes)
        self.assertEqual(result.targets[0].bssid, "02:11:22:33:44:55")
        self.assertTrue(any("SSID" in note and "跳过" in note for note in result.notes))


if __name__ == "__main__":
    unittest.main()
