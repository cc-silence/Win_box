"""导出契约回归，仅使用临时目录与合成密码学向量。"""

import hashlib
import hmac
import os
import struct
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from modules.capture_services.openwrt.result_converter import write_22000
from .export_package import available_formats, export_targets, ExportBackgroundJob
from .hash_import import import_handshake_files
from .models import CrackTarget
from .test_input_regressions import synthetic_capture


class ExportPackageTests(unittest.TestCase):
    """严格转换、显式部分导出、真实异步边界及取消清理。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / "out"
        pcap, _frames, self.ssid, self.password = synthetic_capture()
        source = self.root / "synthetic.cap"
        source.write_bytes(pcap)
        hashes = write_22000(source, self.ssid.decode(), "", self.root / "sample.hc22000")
        self.lines = hashes.read_text(encoding="ascii").splitlines()
        self.target = CrackTarget(hash_file=str(hashes), source=str(source), ssid=self.ssid.decode(),
                                  bssid="02:11:22:33:44:55")

    def rows(self, target=None, partial=False):
        return {fmt: (enabled, reason) for fmt, _label, enabled, reason in
                available_formats(target or self.target, partial)}

    def write_lines(self, lines):
        Path(self.target.hash_file).write_text("\n".join(lines) + "\n", encoding="ascii")

    def pmkid(self):
        fields = self.lines[0].split("*")
        ap, sta = (bytes.fromhex(fields[i]) for i in (3, 4))
        pmk = hashlib.pbkdf2_hmac("sha1", self.password, self.ssid, 4096, 32)
        digest = hmac.new(pmk, b"PMK Name" + ap + sta, hashlib.sha1).digest()[:16]
        return "*".join(("WPA", "01", digest.hex(), fields[3], fields[4], fields[5], "", "", ""))

    def test_roundtrip_both_pairs_independent_crypto_and_unique_names(self):
        # 原始来源损坏仍只使用所选目标工作副本。
        Path(self.target.source).write_bytes(b"damaged shared source")
        paths, notes = export_targets((self.target, self.target), "hccapx", self.out)
        self.assertEqual(len(paths), 2, notes)
        self.assertNotEqual(paths[0], paths[1])
        raw = Path(paths[0]).read_bytes()
        self.assertEqual(len(raw), 786)
        for index, pair in enumerate((0, 2)):
            record = struct.unpack("<4sIBB32sB16s6s32s6s32sH256s", raw[index * 393:(index + 1) * 393])
            sig, version, actual_pair, length, name, keyver, mic, ap, anonce, sta, snonce, size, packet = record
            self.assertEqual((sig, version, actual_pair, keyver), (b"HCPX", 4, pair, 2))
            self.assertEqual(name[:length], self.ssid)
            eapol = packet[:size]
            self.assertEqual(eapol[81:97], bytes(16))
            context = min(ap, sta) + max(ap, sta) + min(anonce, snonce) + max(anonce, snonce)
            for password, expected in ((self.password, True), (b"wrong-password", False)):
                pmk = hashlib.pbkdf2_hmac("sha1", password, self.ssid, 4096, 32)
                kck = hmac.new(pmk, b"Pairwise key expansion\0" + context + b"\0", hashlib.sha1).digest()[:16]
                self.assertEqual(hmac.compare_digest(mic, hmac.new(kck, eapol, hashlib.sha1).digest()[:16]), expected)
        targets, notes = import_handshake_files(paths[:1], self.root / "import", self.root)
        self.assertEqual(len(targets), 1, notes)
        self.assertEqual(Path(targets[0].hash_file).read_text().splitlines(), self.lines)

    def test_native_alias_and_source_are_separate(self):
        self.assertTrue(self.rows()["hccapx"][0])
        Path(self.target.source).unlink()
        self.assertTrue(self.rows()["hccapx"][0])
        self.assertFalse(self.rows()["source"][0])
        paths, notes = export_targets((self.target,), "hc22000", self.out)
        self.assertEqual(Path(paths[0]).read_text().splitlines(), self.lines, notes)
        targets, notes = import_handshake_files((self.target.hash_file,), self.root / "alias", self.root)
        self.assertEqual(len(targets), 1, notes)

    def test_pmkid_and_mixed_require_explicit_consent(self):
        self.write_lines([self.pmkid()])
        self.assertTrue(self.rows()["22000"][0])
        self.assertFalse(self.rows(partial=True)["hccapx"][0])
        self.assertIn("PMKID", self.rows()["hccapx"][1])
        self.write_lines([self.lines[0], self.pmkid()])
        self.assertFalse(self.rows()["hccapx"][0])
        self.assertTrue(self.rows(partial=True)["hccapx"][0])
        self.assertFalse(export_targets((self.target,), "hccapx", self.out)[0])
        paths, notes = export_targets((self.target,), "hccapx", self.out, True)
        self.assertEqual(len(paths), 1)
        self.assertEqual(Path(paths[0]).stat().st_size, 393)
        self.assertIn("导出 1 条，跳过 1 条", notes[0])
        self.assertIn("部分转换", notes[0])

    def test_missing_target_needs_consent_and_does_not_inflate_success(self):
        absent = replace(self.target, hash_file=str(self.root / "absent"))
        self.assertFalse(export_targets((self.target, absent), "hccapx", self.out)[0])
        paths, notes = export_targets((self.target, absent), "hccapx", self.out, True)
        self.assertEqual(len(paths), 1, notes)
        self.assertEqual(len(notes), 2)

    def test_strict_flags_lengths_and_raw_ssid(self):
        fields = self.lines[0].split("*")
        for pair in ("01", "03", "05", "08", "10", "20", "80", "82", "ff"):
            with self.subTest(pair=pair):
                self.write_lines(["*".join(fields[:8] + [pair])])
                self.assertFalse(self.rows()["hccapx"][0])
        for offset, value in ((4, 0), (5, 0x03), (6, 0x08), (81, 1), (98, 1)):
            eapol = bytearray.fromhex(fields[7])
            eapol[offset] = value
            modified = fields[:]
            modified[7] = eapol.hex()
            self.write_lines(["*".join(modified)])
            self.assertFalse(self.rows()["hccapx"][0], (offset, value))
        for size, valid in ((256, True), (257, False)):
            eapol = bytearray.fromhex(fields[7]) + bytes(size - 99)
            eapol[2:4] = (size - 4).to_bytes(2, "big")
            eapol[97:99] = (size - 99).to_bytes(2, "big")
            modified = fields[:]
            modified[7] = eapol.hex()
            self.write_lines(["*".join(modified)])
            self.assertEqual(self.rows()["hccapx"][0], valid)
        fields[5] = b"\xff raw\x00 ".hex()
        self.write_lines(["*".join(fields)])
        paths, notes = export_targets((self.target,), "hccapx", self.out)
        self.assertEqual(len(paths), 1, notes)
        raw = Path(paths[0]).read_bytes()
        self.assertEqual(raw[10:10 + raw[9]], bytes.fromhex(fields[5]))

    def test_other_network_is_never_exported_as_selected_target(self):
        other = self.lines[0].split("*")
        other[3] = "021122334466"
        self.write_lines([self.lines[0], "*".join(other)])
        self.assertFalse(export_targets((self.target,), "22000", self.out)[0])
        paths, notes = export_targets((self.target,), "22000", self.out, True)
        self.assertEqual(Path(paths[0]).read_text().splitlines(), self.lines[:1], notes)

    def test_cancel_timeout_and_write_failure_leave_no_temporary_output(self):
        cancel = threading.Event()
        cancel.set()
        self.assertFalse(export_targets((self.target,), "hccapx", self.out, True, cancel)[0])
        self.assertFalse(export_targets((self.target,), "hccapx", self.out, timeout=0)[0])
        with patch("modules.crack_services.export_package.os.fsync", side_effect=OSError("disk full")):
            self.assertFalse(export_targets((self.target,), "hccapx", self.out)[0])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_cancel_keeps_published_files_and_discards_current_temporary(self):
        from .export_package import _qualify
        cancel = threading.Event()
        writes = []

        def qualify(target, fmt, output=None, check=lambda: None):
            result = _qualify(target, fmt, output, check)
            if output is not None:
                writes.append(output)
                if len(writes) == 2:
                    cancel.set()
            return result

        with patch("modules.crack_services.export_package._qualify", side_effect=qualify):
            paths, notes = export_targets((self.target, self.target), "hccapx", self.out, True, cancel)
        self.assertEqual(len(paths), 1, notes)
        self.assertEqual([str(p) for p in self.out.iterdir()], list(paths))
        self.assertTrue(any("已取消" in note for note in notes))

    def test_changed_work_copy_is_rejected_even_with_partial_consent(self):
        from .export_package import _hccapx_record
        changed = []

        def convert(line):
            if not changed:
                changed.append(True)
                with Path(self.target.hash_file).open("a", encoding="ascii") as handle:
                    handle.write("\n")
            return _hccapx_record(line)

        with patch("modules.crack_services.export_package._hccapx_record", side_effect=convert):
            paths, notes = export_targets((self.target,), "hccapx", self.out, True)
        self.assertFalse(paths)
        self.assertTrue(any("发生变化" in note for note in notes))
        self.assertEqual(list(self.out.iterdir()), [])

    def test_source_copy_remains_explicit_and_does_not_reinterpret_content(self):
        source = Path(self.target.source)
        source.write_bytes(b"original shared bytes")
        paths, notes = export_targets((self.target,), "source", self.out)
        self.assertEqual(Path(paths[0]).read_bytes(), source.read_bytes(), notes)
        self.assertIn("其他网络", self.rows()["source"][1])
        self.assertFalse(export_targets((self.target,), "22000", "")[0])

    def test_dialog_uses_only_precomputed_rows_and_keeps_reasons_visible(self):
        from PySide6.QtWidgets import QApplication, QLabel
        from modules.main_pages.packet_capture.crack.export_dialog import ExportPackageDialog
        app = QApplication.instance() or QApplication([])
        self.write_lines([self.lines[0], self.pmkid()])
        rows = (available_formats(self.target, True),)
        original_open = Path.open

        def guarded_open(path, *args, **kwargs):
            if str(path) in (self.target.hash_file, self.target.source):
                raise AssertionError("UI must not read inputs")
            return original_open(path, *args, **kwargs)

        with patch("pathlib.Path.open", guarded_open):
            dialog = ExportPackageDialog((self.target,), str(self.out), precomputed_formats=rows)
            try:
                dialog.show()
                app.processEvents()
                self.assertFalse(dialog._radios["hccapx"].isEnabled())
                self.assertTrue(any("PMKID" in label.text() and label.isVisible() for label in dialog.findChildren(QLabel)))
                dialog.partial_check.setChecked(True)
                self.assertTrue(dialog._radios["hccapx"].isEnabled())
                dialog._radios["hccapx"].setChecked(True)
                dialog._confirm()
                self.assertEqual(dialog.result(), ("hccapx", str(self.out)))
                self.assertTrue(dialog.allow_partial)
            finally:
                dialog.close()
                dialog.deleteLater()
                app.processEvents()

    def test_real_background_job_uses_service_slot_and_main_thread_completion(self):
        from PySide6.QtWidgets import QApplication
        from modules.crack_services.crack_service import CrackService
        from modules.main_pages.packet_capture.crack.export_dialog import ExportProgressDialog
        app = QApplication.instance() or QApplication([])
        service = CrackService()
        job = ExportBackgroundJob("preflight", ((self.target,),))
        worker_threads, callback_threads = [], []
        original = available_formats

        def probe(*args):
            worker_threads.append(threading.get_ident())
            self.assertTrue(service.has_activity)
            return original(*args)

        dialog = ExportProgressDialog(job, service)
        job.settled.connect(lambda _job: callback_threads.append(threading.get_ident()))
        with patch("modules.crack_services.export_package.available_formats", side_effect=probe):
            self.assertEqual(dialog.exec(), dialog.Accepted)
        self.assertFalse(service.has_activity)
        self.assertNotEqual(worker_threads, [threading.get_ident()])
        self.assertEqual(callback_threads, [threading.get_ident()])
        dialog.deleteLater()
        app.processEvents()

    def test_page_export_passes_selection_and_partial_consent_to_worker(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from modules.crack_services.crack_service import CrackService
        from modules.main_pages.packet_capture_page import PacketCapturePage
        from modules.main_pages.packet_capture.crack.export_dialog import ExportPackageDialog
        app = QApplication.instance() or QApplication([])
        self.write_lines([self.lines[0], self.pmkid()])
        service = CrackService()
        target = replace(self.target, target_id="selected")
        service.snapshot = replace(service.snapshot, targets=(target, replace(target, target_id="excluded")))
        messages, threads = [], []
        service.messageGenerated.connect(lambda text, level: messages.append((text, level)))
        window = QWidget()
        host = SimpleNamespace(crack_service=service, window=lambda: window,
                               crack_tab=SimpleNamespace(collect_settings=lambda: {}),
                               _export_default_dir=lambda _value: str(self.out))

        def choose(dialog):
            dialog.partial_check.setChecked(True)
            dialog._radios["hccapx"].setChecked(True)
            dialog._confirm()
            return dialog.Accepted

        def run(*args, **kwargs):
            threads.append(threading.get_ident())
            self.assertEqual([t.target_id for t in args[0]], ["selected"])
            self.assertTrue(args[3])
            return export_targets(*args, **kwargs)

        with patch.object(ExportPackageDialog, "exec", choose), patch(
                "modules.crack_services.export_package.export_targets", side_effect=run):
            PacketCapturePage._export_crack_targets(host, ("selected",))
        self.assertNotEqual(threads, [threading.get_ident()])
        self.assertEqual(len(list(self.out.glob("*.hccapx"))), 1)
        self.assertTrue(any("选中 1 个目标" in text for text, _level in messages))
        self.assertTrue(any("跳过 1 条" in text for text, _level in messages))
        self.assertFalse(any(level == "success" for _text, level in messages))
        self.assertFalse(service.has_activity)
        window.deleteLater()
        service.deleteLater()
        app.processEvents()

    def test_shutdown_cancels_registered_preflight_before_dialog_returns(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from modules.crack_services.crack_service import CrackService
        from modules.main_pages.packet_capture.crack.export_dialog import ExportProgressDialog
        app = QApplication.instance() or QApplication([])
        service = CrackService()
        job = ExportBackgroundJob("preflight", ((self.target,),))
        original = available_formats

        def delayed(*args):
            self.assertTrue(job.cancel.wait(3))
            return original(*args)

        dialog = ExportProgressDialog(job, service)
        QTimer.singleShot(20, service.shutdown)
        with patch("modules.crack_services.export_package.available_formats", side_effect=delayed):
            self.assertEqual(dialog.exec(), dialog.Rejected)
        self.assertTrue(job.cancel.is_set())
        self.assertFalse(service.has_activity)
        self.assertIsNone(job.result)
        dialog.deleteLater()
        service.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
