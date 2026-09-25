"""信号名称优先尝试；仅合成 PMKID、临时文件及内置 CPU。"""

import hashlib
import hmac
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch

from .models import CrackTarget
from .hashcat_runner import HashcatPlan, HashcatRunner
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
        self.assertEqual(self.calls, [1])
        self.assertTrue(result["cracked"])
        self.assertEqual(result["password"], "SSIDTest")
        self.assertEqual(result["found_dictionary"], "信号名称")

    def test_missed_name_continues_to_selected_dictionary(self):
        self.hash.write_text(hash_line(password=b"otherpass"), encoding="ascii")
        result = TimeoutRecovery().run(self.worker, self.plan, self.factory)
        self.assertEqual(self.calls, [1])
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

    def test_batch_names_are_deduplicated_sorted_and_lossless(self):
        from .ssid_candidate import candidates_for_targets
        values = (b"NameTest1", b"NameTest0", b"NameTest1", b"line\nname", b"\xff" * 8)
        targets = tuple(CrackTarget(ssid="masked", ssid_hex=value.hex()) for value in values)
        expected = tuple(sorted(set(values)))
        self.assertEqual(candidates_for_targets(targets + (CrackTarget(ssid="short"),)), expected)
        self.assertEqual(candidates_for_targets(reversed(targets)), expected)

    def test_no_work_is_not_reported_as_dictionary_exhaustion(self):
        result = TimeoutRecovery().run(self.worker, replace(self.plan, dictionaries=(), ssid_candidate=b""), self.factory)
        self.assertTrue(result["incomplete"])
        self.assertFalse(result["exhausted"])
        self.assertFalse(self.calls)

    def test_only_first_dictionary_receives_name_candidate(self):
        plans = []
        def factory(plan, progress, message):
            plans.append(plan)
            return Mock(run=Mock(return_value={"exhausted": True}))
        plan = replace(self.plan, dictionaries=(str(self.dictionary), "second.txt"))
        TimeoutRecovery().run(self.worker, plan, factory)
        self.assertEqual([p.selected_job for p in plans], [1, 2])
        self.assertEqual([p.ssid_candidate for p in plans], [b"SSIDTest", b""])


class GpuMergedPlanTests(unittest.TestCase):
    """合成进程验证合并输入、结果归属及取消后的恢复身份。"""
    setUp = SsidCandidateTests.setUp

    def run_once(self, plan, cancel=False, password=b""):
        args = []
        def progress(payload):
            if cancel and payload.get("phase_id", "").endswith(":startup"):
                runner.request_stop()
        def spawn(command, **kwargs):
            args.append(command)
            return queue_fixtures.FakeProcess(code=0 if password else 1)
        runner = HashcatRunner(plan, progress)
        with patch("modules.crack_services.hashcat_runner.is_windows", return_value=False), \
                patch("modules.crack_services.hashcat_runner.subprocess_creationflags", return_value=0), \
                patch("modules.crack_services.hashcat_runner.subprocess.Popen", side_effect=spawn), \
                patch("modules.crack_services.hashcat_runner.capture_process", return_value=
                      subprocess.CompletedProcess([], 0, password.hex().encode())):
            result = runner.run()
        self.assertIsNone(runner._process)
        self.assertIsNone(runner._pump)
        self.assertEqual(len(args), 1)
        return result, args[0]

    def gpu_plan(self):
        exe = self.root / "fake.exe"
        exe.write_bytes(b"synthetic executable")
        return replace(self.plan, exe=str(exe), cpu_only=False, selected_job=1,
                       potfile=self.plan.session_dir / "test.potfile")

    def test_name_hit_in_same_process_has_correct_origin(self):
        result, args = self.run_once(self.gpu_plan(), password=b"SSIDTest")
        self.assertTrue(result["cracked"])
        self.assertEqual(result["found_dictionary"], "信号名称")
        self.assertEqual(args[-1], str(self.dictionary))
        self.assertEqual(Path(args[-2]).read_bytes(), b"$HEX[5353494454657374]\n")

    def test_dictionary_hit_in_same_process_has_correct_origin(self):
        result, _ = self.run_once(self.gpu_plan(), password=b"otherpass")
        self.assertTrue(result["cracked"])
        self.assertEqual(result["found_dictionary"], "dictionary.txt")

    def test_cancel_then_restore_keeps_identity_and_no_false_completion(self):
        plan = self.gpu_plan()
        result, args = self.run_once(plan, cancel=True)
        self.assertTrue(result["cancelled"])
        self.assertFalse(list(plan.session_dir.glob("*.exhausted")))
        restore = Path(args[args.index("--restore-file-path") + 1])
        restore.write_bytes(b"synthetic safe checkpoint")
        result, resumed = self.run_once(plan, cancel=True)
        self.assertTrue(result["cancelled"])
        self.assertIn("--restore", resumed)
        self.assertEqual(resumed[resumed.index("--restore-file-path") + 1], str(restore))
        self.assertEqual(restore.read_bytes(), b"synthetic safe checkpoint")
        self.assertFalse(list(plan.session_dir.glob("*.exhausted")))
        result, changed = self.run_once(replace(plan, ssid_candidate=b"ChangedSSID"), cancel=True)
        self.assertTrue(result["cancelled"])
        self.assertNotIn("--restore", changed)
        self.assertNotEqual(changed[changed.index("--restore-file-path") + 1], str(restore))


class GpuSsidQueueTests(queue_fixtures.CrackQueueFixture):
    def spawn(self, args, **kwargs):
        """在会话清理前记录临时候选，用于验证同一进程的两个输入。"""
        if "-a" in args and len(args) > args.index("-a") + 3:
            self.candidate_bytes = Path(args[-2]).read_bytes()
        return super().spawn(args, **kwargs)

    def test_gpu_attempt_uses_name_before_regular_dictionary(self):
        target = self.service.snapshot.targets[0]
        self.service.snapshot = replace(self.service.snapshot, targets=(replace(target, ssid="SSIDTest", ssid_hex=b"SSIDTest".hex()),))
        with patch("modules.crack_services.gpu_backend.GpuBackendPolicy.prepare", return_value=()), \
                patch("modules.crack_services.gpu_backend.GpuBackendPolicy.bind", return_value=None):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertEqual(self.candidate_bytes, b"$HEX[5353494454657374]\n")
        self.assertEqual(Path(self.args[0][-1]), self.root / "dict.txt")
        self.assertEqual((self.root / "dict.txt").read_text(), "synthetic fixture")
        self.assertTrue(all("--backend-ignore-metal" not in args for args in self.args))
        self.assertEqual(self.service.snapshot.targets[0].status, "exhausted")


if __name__ == "__main__":
    unittest.main()
