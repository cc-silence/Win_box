"""合成输入验证网络去重、持久身份和异步提交；不运行破解。"""

import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from .background_job import CrackBackgroundJob
from .crack_service import CrackService
from .hash_import import import_handshake_files
from .import_policy import network_identity
from .models import CrackTarget, CrackProgress, TargetGroup
from .test_capture_fixtures import classic, packets
from modules.config_services.capture_settings_manager import CaptureSettingsManager


def record(name=b"Network", ap="a41122334455", sta="66778899aabb", mic="11"):
    return f"WPA*01*{mic * 16}*{ap}*{sta}*{name.hex()}***\n"


class ImportDuplicatesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.service = CrackService()
        self.messages = []
        self.service.messageGenerated.connect(lambda text, level: self.messages.append((text, level)))
        self.notices = []
        self.service.taskFinishedNotice.connect(lambda title, text: self.notices.append((title, text)))

    def tearDown(self):
        self.finish()
        self.service.shutdown()

    def finish(self):
        deadline = time.monotonic() + 5
        while self.service.is_busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.002)
        self.assertFalse(self.service.is_busy)

    def source(self, name, text):
        path = self.root / name
        path.write_bytes(text.encode("ascii") if isinstance(text, str) else text)
        return path

    def run_import(self, paths, existing=()):
        return import_handshake_files(paths, self.root / "work", "", existing_targets=existing)

    def commit(self, result):
        job = CrackBackgroundJob("import", ())
        job.result = result
        self.service._background_job = job
        self.service._on_background_done(job)
        self.finish()

    def test_batch_copies_and_different_handshakes_skip_same_network(self):
        paths = [self.source("one.22000", record()), self.source("copy.hc22000", record()),
                 self.source("other.22000", record(sta="123456789abc", mic="22"))]
        result = self.run_import(paths)
        self.assertEqual((len(result.targets), result.skipped), (1, 2))
        self.assertEqual(Path(result.targets[0].hash_file).read_text(), record())
        self.assertEqual(len(list(result.owned[0][0].iterdir())), 1)
        self.assertEqual(paths[0].read_text(), record())
        self.assertEqual(result.skipped_names, ("Network", "Network"))

    def test_in_batch_duplicate_names_reach_completion_notice(self):
        source = self.source("one.22000", record())
        result = self.run_import([source, source])
        self.assertEqual((len(result.targets), result.skipped), (1, 1))
        self.assertEqual(result.skipped_names, ("Network",))
        self.notices.clear()
        self.commit(result)
        notice = next((text for title, text in self.notices if title == "导入完成"), "")
        self.assertIn("存在已经导入的重复信号", notice)
        self.assertIn("Network", notice)
        self.assertNotIn("之前已跑过", notice)

    def test_current_and_history_duplicates_reported_separately(self):
        self.service.configure_state(CaptureSettingsManager(self.root / "settings.json"))
        current = self.run_import([self.source("current.22000", record(b"Current"))]).targets[0]
        past = replace(current, target_id="past", ssid="Past", ssid_hex=b"Past".hex(), status="exhausted")
        self.service.history.record_completed(past, None, "", False, {})
        self.service.snapshot = replace(self.service.snapshot, targets=(current,), root_order=(current.target_id,))
        source = self.source("mixed.22000", record(b"Current") + record(b"Past") + record(b"New"))
        result = import_handshake_files([source], self.root / "mixed-work", "", existing_targets=(current,),
                                        history_identities=self.service.history.identities)
        self.assertEqual((len(result.targets), result.skipped), (1, 2))
        self.assertEqual(len(result.current_duplicate_names), 1)
        self.assertEqual(len(result.history_duplicate_names), 1)
        self.assertIn("Current", result.current_duplicate_names[0])
        self.assertIn("Past", result.history_duplicate_names[0])
        self.commit(result)
        notice = self.notices[-1][1]
        self.assertIn("存在已经导入的重复信号", notice)
        self.assertIn("以下信号之前已跑过", notice)
        self.assertIn("详情请到“跑包记录”查看", notice)
        self.assertLess(notice.index("Current"), notice.index("以下信号之前已跑过"))
        self.assertGreater(notice.index("Past"), notice.index("以下信号之前已跑过"))

    def test_history_created_before_import_commit_reported_as_history(self):
        self.service.configure_state(CaptureSettingsManager(self.root / "settings.json"))
        result = self.run_import([self.source("race.22000", record())])
        completed = replace(result.targets[0], status="exhausted")
        self.service.history.record_completed(completed, None, "", False, {})
        self.commit(result)
        self.assertEqual(self.service.snapshot.targets, ())
        notice = self.notices[-1][1]
        self.assertIn("以下信号之前已跑过", notice)
        self.assertNotIn("存在已经导入的重复信号", notice)

    def test_exact_bytes_case_spaces_and_and_identity(self):
        values = [(b"Network", "a41122334455"), (b"network", "a41122334455"),
                  (b" Network ", "a41122334455"), (b"Network", "a41122334456"),
                  (b"\xff", "a41122334455"), (b"\xfe", "a41122334455")]
        source = self.source("many.22000", "".join(record(n, ap) for n, ap in values) * 2)
        result = self.run_import([source, self.source("copy.22000", source.read_bytes())])
        self.assertEqual(len(result.targets), 6)
        self.assertEqual(result.skipped, 6)
        self.assertEqual({network_identity(t) for t in result.targets}, set(values))
        target = result.targets[0]
        for mac in ("A4:11:22:33:44:55", "a4-11-22-33-44-55", "a411.2233.4455"):
            self.assertEqual(network_identity(replace(target, bssid=mac)), network_identity(target))
        self.assertIsNone(network_identity(CrackTarget(ssid="", bssid=target.bssid)))
        self.assertIsNone(network_identity(CrackTarget(ssid="\ufffd", bssid=target.bssid)))

    def test_capture_hash_and_hccapx_cross_format(self):
        from .export_package import _hccapx_record
        cap = self.source("capture.cap", classic(packets(False)))
        first = self.run_import([cap])
        text = Path(first.targets[0].hash_file).read_text()
        hash_path = self.source("copy.22000", text)
        hcx = self.source("copy.hccapx", b"".join(_hccapx_record(line) for line in text.splitlines()))
        result = self.run_import([cap, hash_path, hcx])
        self.assertEqual((len(result.targets), result.skipped), (1, 2))

    def test_existing_completed_targets_unchanged_all_skipped_notice(self):
        source = self.source("one.22000", record())
        original = self.run_import([source]).targets[0]
        old = replace(original, status="cracked", selected=True, attempt=9, elapsed_seconds=123,
                      progress=CrackProgress(current=71), group_id="group", result_file="result.txt")
        self.service.snapshot = replace(self.service.snapshot, targets=(old,), groups=(TargetGroup("group", "Done"),),
                                        root_order=("group",), found_count=1)
        self.service._final_passwords[old.target_id] = "saved"
        before = Path(old.hash_file).read_bytes()
        result = self.run_import([self.source("another.22000", record(mic="22"))], (old,))
        self.assertEqual((len(result.targets), result.skipped), (0, 1))
        self.commit(result)
        self.assertEqual(self.service.snapshot.targets, (old,))
        self.assertEqual(self.service.snapshot.found_count, 1)
        self.assertEqual(self.service._final_passwords[old.target_id], "saved")
        self.assertEqual(Path(old.hash_file).read_bytes(), before)
        self.assertFalse(result.owned[0][0].exists())
        self.assertIn(("导入完成：实际新增 0 个信号，跳过 1 个重复信号。", "warning"), self.messages)

    def test_live_callback_duplicate_and_group_state_preserved(self):
        result = self.run_import([self.source("batch.22000", record() + record(b"Other"))])
        old = replace(result.targets[0], hash_file=str(self.source("old.22000", record())),
                      target_id="live", status="exhausted", selected=True)
        self.service.snapshot = replace(self.service.snapshot, targets=(old,), groups=(TargetGroup("live-group", "Renamed", False),))
        self.service._import_groups = (TargetGroup("live-group", "Stale", True),)
        self.commit(result)
        self.assertIs(self.service.snapshot.targets[0], old)
        self.assertEqual(len(self.service.snapshot.targets), 2)
        self.assertEqual(self.service.snapshot.groups, (TargetGroup("live-group", "Renamed", False),))
        self.assertFalse(Path(result.targets[0].hash_file).exists())
        self.assertTrue(Path(result.targets[1].hash_file).exists())
        self.assertTrue(Path(old.hash_file).exists())
        self.assertFalse(self.service.snapshot.targets[1].selected)

    def test_malformed_duplicate_package_remains_validation_error(self):
        old = self.run_import([self.source("ok.22000", record())]).targets[0]
        result = self.run_import([self.source("bad.22000", record() + "invalid\n")], (old,))
        self.assertEqual((len(result.targets), result.skipped), (0, 0))
        self.assertIn("第 2 行", "".join(result.notes))

    def test_legacy_lossy_name_reads_exact_working_bytes_without_mutation(self):
        source = self.source("bytes.22000", record(b"\xff"))
        old = CrackTarget(hash_file=str(source), ssid="\ufffd", bssid="A4:11:22:33:44:55", status="cracked")
        result = self.run_import([source, self.source("distinct.22000", record(b"\xfe"))], (old,))
        self.assertEqual((len(result.targets), result.skipped), (1, 1))
        self.assertEqual(result.targets[0].ssid_hex, "fe")
        self.assertEqual(old.ssid_hex, "")

    def test_persisted_raw_identity_and_existing_duplicates_grandfathered(self):
        manager = CaptureSettingsManager(self.root / "settings.json")
        self.service.configure_state(manager)
        target = self.run_import([self.source("bytes.22000", record(b"\xff"))]).targets[0]
        duplicate = replace(target, target_id="grandfathered")
        self.service.snapshot = replace(self.service.snapshot, targets=(target, duplicate))
        self.assertTrue(self.service._persist_targets())
        restored = CrackService()
        restored.configure_state(manager)
        self.assertEqual([t.ssid_hex for t in restored.snapshot.targets], ["ff", "ff"])
        restored.shutdown()

    def test_actual_background_import_reenables_and_freezes_existing(self):
        source = self.source("one.22000", record())
        with patch("pathlib.Path.home", return_value=self.root):
            self.assertTrue(self.service.import_files_async([source, source], {"mask": "unchanged"}))
            self.assertFalse(self.service.import_files_async([source], {}))
            self.finish()
            old = self.service.snapshot.targets
            self.assertTrue(self.service.import_files_async([source], {}))
            self.finish()
        self.assertEqual(self.service.snapshot.targets, old)
        self.assertEqual(len(old), 1)

    def test_cleanup_rejects_changed_owned_file_and_protects_live_source(self):
        result = self.run_import([self.source("one.22000", record())])
        path = Path(result.targets[0].hash_file)
        retained = CrackTarget(source=str(path))
        result.cleanup((retained,), Event())
        self.assertTrue(path.exists())
        path.write_text("modified", encoding="ascii")
        with self.assertRaises(ValueError):
            result.cleanup((), Event())
        self.assertEqual(path.read_text(), "modified")

    def test_cancelled_callback_cleans_only_new_artifacts(self):
        source = self.source("one.22000", record())
        result = self.run_import([source])
        job = CrackBackgroundJob("import", ())
        job.result = result
        job.cancel.set()
        self.service._background_job = job
        self.service._on_background_done(job)
        self.finish()
        self.assertFalse(self.service.snapshot.targets)
        self.assertFalse(result.owned[0][0].exists())
        self.assertEqual(source.read_text(), record())
        self.assertFalse(any(level == "success" for _text, level in self.messages))

    def test_failed_state_commit_cleans_new_outputs_and_keeps_old(self):
        old = self.run_import([self.source("old.22000", record())]).targets[0]
        self.service.snapshot = replace(self.service.snapshot, targets=(old,))
        result = self.run_import([self.source("new.22000", record(b"Other"))], (old,))
        with patch.object(self.service, "_persist_targets", return_value=False):
            self.commit(result)
        self.assertEqual(self.service.snapshot.targets, (old,))
        self.assertTrue(Path(old.hash_file).exists())
        self.assertFalse(result.owned[0][0].exists())
        self.assertFalse(any(level == "success" for _text, level in self.messages))

    def test_new_membership_and_reentrant_mutation_guard(self):
        source = self.source("many.22000", record() + record(b"Other"))
        result = self.run_import([source])
        self.service._import_groups = (TargetGroup("new", "Folder"),)
        self.service._import_membership = {str(source): "new"}
        attempts = []
        self.service.targetsChanged.connect(lambda: attempts.append(self.service.clear_targets()))
        self.commit(result)
        self.assertEqual(attempts, [0])
        self.assertEqual({t.group_id for t in self.service.snapshot.targets}, {"new"})
        self.assertEqual({t.target_id for t in self.service.snapshot.targets}, {t.target_id for t in result.targets})
