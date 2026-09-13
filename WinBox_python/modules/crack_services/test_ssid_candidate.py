"""信号名称优先尝试；仅合成 PMKID、临时文件及内置 CPU。"""

import hashlib
import hmac
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch

from .models import CrackTarget
from .hashcat_runner import HashcatPlan
from .native_cpu_runner import NativeCpuRunner
from .ssid_candidate import candidate_for_target, dictionary_for_plan
from .timeout_recovery import TimeoutRecovery
from . import test_crack_queue as queue_fixtures


def hash_line(name=b"SSIDTest", password=b"SSIDTest"):
    ap, sta = bytes.fromhex("021122334455"), bytes.fromhex("0266778899aa")
    key = hashlib.pbkdf2_hmac("sha1", password, name, 4096, 32)
    mic = hmac.digest(key, b"PMK Name" + ap + sta, "sha1")[:16]
    return f"WPA*01*{mic.hex()}*{ap.hex()}*{sta.hex()}*{name.hex()}***\n"


class SsidCandidateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.hash = self.root / "target.22000"
        self.dictionary = self.root / "dictionary.txt"
        self.hash.write_text(hash_line(), encoding="ascii")
        self.dictionary.write_bytes(b"otherpass\n")
        self.plan = HashcatPlan(hash_file=str(self.hash), cpu_only=True, cpu_threads=1,
            dictionaries=(str(self.dictionary),), session_dir=self.root / "session", ssid_candidate=b"SSIDTest")
        self.worker = SimpleNamespace(_cancel=Event(), _runner=None,
            progress=SimpleNamespace(emit=Mock()), message=SimpleNamespace(emit=Mock()))
        self.calls = []

    def factory(self, plan, progress, message):
        self.calls.append(plan.selected_job)
        return NativeCpuRunner(plan, progress, message)

    def test_matching_name_stops_before_dictionary(self):
        result = TimeoutRecovery().run(self.worker, self.plan, self.factory)
        self.assertEqual(self.calls, [-1])
        self.assertTrue(result["cracked"])
        self.assertEqual(result["password"], "SSIDTest")
        self.assertEqual(result["found_dictionary"], "信号名称")

    def test_missed_name_continues_to_selected_dictionary(self):
        self.hash.write_text(hash_line(password=b"otherpass"), encoding="ascii")
        result = TimeoutRecovery().run(self.worker, self.plan, self.factory)
        self.assertEqual(self.calls, [-1, 1])
        self.assertEqual(result["password"], "otherpass")
        self.assertEqual(result["found_dictionary"], "dictionary.txt")

    def test_disabled_and_name_only_and_cancelled(self):
        result = TimeoutRecovery().run(self.worker, replace(self.plan, ssid_candidate=b""), self.factory)
        self.assertEqual(self.calls, [1])
        self.assertFalse(result.get("cracked"))
        self.calls.clear()
        result = TimeoutRecovery().run(self.worker, replace(self.plan, dictionaries=()), self.factory)
        self.assertTrue(result["cracked"])
        self.assertEqual(self.calls, [-1])
        self.calls.clear()
        self.worker._cancel.set()
        self.assertTrue(TimeoutRecovery().run(self.worker, self.plan, self.factory)["cancelled"])
        self.assertFalse(self.calls)

    def test_name_bytes_never_come_from_filename_group_or_masked_display(self):
        target = CrackTarget(ssid="display", ssid_hex=b" exact name ".hex(), source="wrong-name.cap", group_id="wrong-group")
        self.assertEqual(candidate_for_target(target), b" exact name ")
        for name in ("", "short", "__hidden__", "\ufffd" * 8, "a" * 33):
            self.assertFalse(candidate_for_target(replace(target, ssid=name, ssid_hex="")))
        self.assertFalse(candidate_for_target(replace(target, ssid_hex="invalid")))

    def test_gpu_hex_candidate_preserves_unicode_newlines_and_literal_hex(self):
        for name in ("中文信号".encode(), b"line\nname", b"$HEX[61]", b"\xff" * 8):
            plan = replace(self.plan, ssid_candidate=name, selected_job=-1, cpu_only=False)
            path = Path(dictionary_for_plan(plan))
            self.assertEqual(path.read_bytes(), b"$HEX[" + name.hex().encode() + b"]\n")
            stamp = path.stat().st_mtime_ns
            self.assertEqual(dictionary_for_plan(plan), str(path))
            self.assertEqual(path.stat().st_mtime_ns, stamp)
            job = next(plan.iter_jobs(Event(), Mock()))
            self.assertEqual((job[0], job[2], plan.dictionary_name(job[0], job[1], job[2])), ("dict", -1, "信号名称"))

    def test_no_work_is_not_reported_as_dictionary_exhaustion(self):
        result = TimeoutRecovery().run(self.worker, replace(self.plan, dictionaries=(), ssid_candidate=b""), self.factory)
        self.assertTrue(result["incomplete"])
        self.assertFalse(result["exhausted"])
        self.assertFalse(self.calls)


class GpuSsidQueueTests(queue_fixtures.CrackQueueFixture):
    def test_gpu_attempt_uses_name_before_regular_dictionary(self):
        target = self.service.snapshot.targets[0]
        self.service.snapshot = replace(self.service.snapshot, targets=(replace(target, ssid="SSIDTest", ssid_hex=b"SSIDTest".hex()),))
        with patch("modules.crack_services.gpu_backend.GpuBackendPolicy.prepare", return_value=()):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(len(self.args), 2)
        self.assertEqual(Path(self.args[0][-1]).read_bytes(), b"$HEX[5353494454657374]\n")
        self.assertEqual(Path(self.args[1][-1]), self.root / "dict.txt")
        self.assertTrue(all("--backend-ignore-metal" not in args for args in self.args))
        self.assertEqual(self.service.snapshot.targets[0].status, "exhausted")


if __name__ == "__main__":
    unittest.main()
