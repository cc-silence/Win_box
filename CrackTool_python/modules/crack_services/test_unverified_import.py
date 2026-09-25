"""计数不匹配导入确认边界；仅合成数据及临时目录。"""

import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from .capture_import_warning import CaptureImportWarning
from .hash_import import prepare_cap_ssids, import_handshake_files
from . import test_format_intake as fixtures, test_input_regressions as input_fixtures


class UnverifiedImportTests(unittest.TestCase):
    setUp = fixtures.FormatIntakeTests.setUp
    management = fixtures.FormatIntakeTests.management
    write_capture = fixtures.FormatIntakeTests.write_capture
    verify_hash = input_fixtures.InputRegressions.verify_hash

    def sample(self, kind="m1m2", name="uncertain.cap"):
        from .test_input_regressions import synthetic_capture
        _raw, frames, _ssid, self.password = synthetic_capture()
        first = bytearray(frames[0 if kind == "m1m2" else 2])
        first[32 + 9:32 + 17] = (10).to_bytes(8, "big")
        self.frames = [bytes(first), frames[1]]
        return self.write_capture(name, [self.management(8)])

    def test_confirmation_required_and_real_mic_preserved_for_both_pairs(self):
        for kind, flag in (("m1m2", "80"), ("m2m3", "82")):
            with self.subTest(kind=kind):
                source = self.sample(kind)
                original = source.read_bytes()
                names, diagnostics = prepare_cap_ssids((source,))
                warning = diagnostics[str(source)]
                self.assertIsInstance(warning, CaptureImportWarning)
                denied = import_handshake_files((source,), self.root / "denied", "", names)
                self.assertFalse(denied.targets)
                result = import_handshake_files((source,), self.root / "allowed", "", names,
                                               unverified_captures={str(source): warning})
                self.assertEqual(len(result.targets), 1, result.notes)
                line = Path(result.targets[0].hash_file).read_text().strip()
                self.assertEqual(line.split("*")[-1], flag)
                self.verify_hash(line)
                self.assertIn("不确定", result.targets[0].note)
                self.assertEqual(source.read_bytes(), original)

    def test_missing_fields_or_other_station_cannot_be_forced(self):
        for case in ("m1-only", "zero-mic", "other-station", "version", "empty"):
            with self.subTest(case=case):
                source = self.sample()
                if case == "m1-only":
                    self.frames = self.frames[:1]
                elif case == "empty":
                    self.frames = []
                else:
                    second = bytearray(self.frames[1])
                    if case == "zero-mic":
                        second[32 + 81:32 + 97] = bytes(16)
                    elif case == "version":
                        second[32 + 6] = 0x09
                    else:
                        second[15] ^= 1
                    self.frames[1] = bytes(second)
                self.write_capture(source.name, [self.management(8)])
                names, diagnostics = prepare_cap_ssids((source,))
                self.assertIsNone(names[str(source)])
                self.assertNotIsInstance(diagnostics[str(source)], CaptureImportWarning)
                self.assertFalse(import_handshake_files((source,), self.root / "blocked", "", names,
                    unverified_captures={str(source): True}).targets)

    def test_changed_source_requires_new_confirmation_and_cancel_adds_nothing(self):
        source = self.sample()
        names, diagnostics = prepare_cap_ssids((source,))
        source.write_bytes(source.read_bytes() + b"changed")
        result = import_handshake_files((source,), self.root / "changed", "", names,
                                       unverified_captures=diagnostics)
        self.assertFalse(result.targets)
        cancel = Event()
        cancel.set()
        result = import_handshake_files((source,), self.root / "cancelled", "", names,
                                       cancel_event=cancel, unverified_captures=diagnostics)
        self.assertFalse(result.targets)

    def test_service_confirmation_through_real_background_import(self):
        from PySide6.QtCore import QCoreApplication
        from .crack_service import CrackService
        app = QCoreApplication.instance() or QCoreApplication([])
        source = self.sample()
        for approved in (False, True):
            with self.subTest(approved=approved), patch.object(Path, "home", return_value=self.root):
                service = CrackService()
                received = []
                def confirm(prepared):
                    received.append(prepared)
                    service.finish_import_preparation(prepared,
                        unverified_paths=(str(source),) if approved else ())
                service.importPrepared.connect(confirm)
                try:
                    self.assertTrue(service.prepare_import_async((str(source),), {}))
                    deadline = time.monotonic() + 5
                    while service.has_activity and time.monotonic() < deadline:
                        app.processEvents()
                        time.sleep(.002)
                    self.assertFalse(service.has_activity)
                    self.assertEqual(len(received), 1)
                    self.assertEqual(len(service.snapshot.targets), int(approved))
                finally:
                    service.shutdown()
                    service.deleteLater()


if __name__ == "__main__":
    unittest.main()
