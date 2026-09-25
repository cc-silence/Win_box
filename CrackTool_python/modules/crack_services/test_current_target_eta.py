"""当前目标 ETA 的有界合成测试，不运行外部引擎或扫描大型字典。"""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

from .current_target_eta import CurrentTargetEta
from .dictionary_completion import DictionaryCompletion
from .hashcat_runner import HashcatPlan, HashcatRunner
from .native_cpu_runner import NativeCpuRunner


class CurrentTargetEtaTests(unittest.TestCase):
    """验证未知边界、统计身份及暂停采样，计时完全可控。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.target = self.root / "one.22000"
        self.target.write_bytes(b"synthetic")
        self.files = [self.root / "a.txt", self.root / "b.txt"]
        for path, size in zip(self.files, (100, 200)):
            path.write_bytes(b"x" * size)
        self.plan = HashcatPlan(hash_file=str(self.target), dictionaries=tuple(map(str, self.files)),
                                session_dir=self.root / "session", cpu_only=True)
        self.events = []

    def ledger(self, plan=None):
        ledger = CurrentTargetEta(plan or self.plan, self.events.append, Event())
        ledger.prepare()
        ledger.begin(1)
        return ledger

    def sample(self, ledger, current=50, total=100, rate=10):
        ledger.progress({"phase_id": "job:compute", "current": current, "total": total,
                         "eta_rate": rate, "detail": "sample"})

    def test_two_known_dictionaries_sum_only_current_target(self):
        ledger = self.ledger()
        self.sample(ledger)
        self.assertEqual(self.events[-1]["eta"], "约 00:00:25")
        self.assertEqual((self.events[-1]["current"], self.events[-1]["total"]), (50, 100))
        ledger.completed()
        self.assertEqual(self.events[-1]["eta"], "约 00:00:20")
        ledger.begin(2)
        self.sample(ledger, 100, 200)
        self.assertEqual(self.events[-1]["eta"], "00:00:10")
        ledger.finished()
        self.assertEqual(self.events[-1]["eta"], "00:00:00")

    def test_unknown_future_keeps_current_detail(self):
        ledger = self.ledger(replace(self.plan, cpu_only=False))
        self.sample(ledger)
        self.assertEqual(self.events[-1]["eta"], "估算中")
        self.assertIn("00:00:05", self.events[-1]["detail"])
        ledger.begin(2)
        self.sample(ledger)
        self.assertEqual(self.events[-1]["eta"], "00:00:05")

    def test_mask_unknown_and_archive_members_not_prematurely_complete(self):
        for plan in (replace(self.plan, mask="?d?d"),
                     replace(self.plan, dictionaries=(str(self.root / "unknown.zip"),))):
            ledger = self.ledger(plan)
            self.sample(ledger, 100, 100)
            ledger.completed()
            self.assertEqual(self.events[-1]["eta"], "估算中")
            ledger.finished()
            self.assertEqual(self.events[-1]["eta"], "00:00:00")

    def test_pause_and_preparation_do_not_add_rate_samples(self):
        ledger = self.ledger(replace(self.plan, dictionaries=(str(self.files[0]),)))
        with patch("modules.crack_services.current_target_eta.time.monotonic", return_value=0) as clock:
            ledger.progress({"phase_id": "job:prepare", "current": 100, "total": 100})
            clock.return_value = 1000
            self.sample(ledger, 0, 100, 0)
            clock.return_value = 1002
            self.sample(ledger, 20, 100, 0)
            self.assertEqual(ledger.rate, 10)
            before = self.events[-1]
            ledger.progress({"paused": True})
            count = len(self.events)
            clock.return_value = 2000
            self.sample(ledger, 90, 100, 0)
            self.assertEqual(len(self.events), count)
            ledger.progress({"paused": False})
            self.sample(ledger, 20, 100, 0)
            self.assertEqual(self.events[-1]["eta"], before["eta"])
            clock.return_value = 2002
            self.sample(ledger, 40, 100, 0)
            self.assertEqual(ledger.rate, 10)

    def test_completed_history_skipped_without_dictionary_content_read(self):
        provenance = (os.path.normcase(str(self.files[1].resolve())), "")
        DictionaryCompletion(self.plan, provenance).commit()
        self.files[1].write_bytes(b"changed size and time")
        with patch.object(Path, "open", side_effect=AssertionError("no dictionary content read")):
            # Only the small completion marker may be read.
            with patch.object(DictionaryCompletion, "exists", autospec=True,
                              side_effect=lambda marker: marker.key == DictionaryCompletion(self.plan, provenance).key):
                ledger = self.ledger()
        self.sample(ledger)
        self.assertEqual(self.events[-1]["eta"], "00:00:05")

    def test_gpu_complete_cache_reused_only_matching_target_and_strategy(self):
        plan = replace(self.plan, cpu_only=False)
        ledger = self.ledger(plan)
        ledger.begin(2)
        self.sample(ledger, 200, 200)
        self.assertFalse(plan.eta_stats)
        ledger.completed()
        ledger = self.ledger(plan)
        self.sample(ledger)
        self.assertEqual(self.events[-1]["eta"], "00:00:25")
        other = self.root / "second.22000"
        other.write_bytes(b"other target")
        for changed in (replace(plan, hash_file=str(other)), replace(plan, workload=1),
                        replace(plan, device_ids=("2",))):
            ledger = self.ledger(changed)
            self.sample(ledger)
            self.assertEqual(self.events[-1]["eta"], "估算中")

    def test_real_cpu_runner_two_dictionaries_and_skip(self):
        from .test_native_cpu import fixture
        self.target.write_text(fixture(), encoding="ascii")
        for path in self.files:
            path.write_bytes(b"incorrect\n" * 8)
        clock_value = [100.0]

        def verify(*_):
            clock_value[0] += 1
            return False

        with patch("modules.crack_services.native_cpu_runner.time.monotonic", side_effect=lambda: clock_value[0]), \
                patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify), \
                patch("modules.platform_services.windows_compute_host.cpu_model_name", return_value="test"):
            runner = NativeCpuRunner(replace(self.plan, cpu_threads=1), self.events.append)
            result = runner.run()
        self.assertTrue(result["exhausted"], result)
        partial = next(p for p in self.events if p.get("current") == 40 and p.get("job_index") == 1)
        self.assertEqual(partial["eta"], "00:00:04")
        self.assertEqual(partial["target_eta"], "估算中")
        self.assertEqual(self.events[-1]["target_eta"], "00:00:00")
        self.assertEqual(partial["average_speed"], 1)
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=AssertionError("must skip")):
            self.assertTrue(NativeCpuRunner(self.plan).run()["exhausted"])

    def test_gpu_pause_capability_retained(self):
        self.assertTrue(HashcatRunner.SUPPORTS_PAUSE)

    def test_gpu_dictionary_metadata_and_status_units_are_not_confused(self):
        from collections import deque
        plan = replace(self.plan, cpu_only=False)
        ledger = self.ledger(plan)
        ledger.begin(2)
        runner = HashcatRunner(plan, ledger.progress)
        runner._block, runner._recent_lines = {}, deque(maxlen=200)
        runner._last_emit = 0
        for line in ("Dictionary cache hit:", "* Words.....: 10", "* Bytes.....: 200",
                     "* Keyspace..: 10", "Progress.........: 100/200", "Time.Estimated...: date (10 secs)"):
            runner._parse_status_line(line, "test")
        ledger.completed()
        saved = plan.eta_stats[ledger.current_key]
        self.assertEqual(saved, {"words": 10, "bytes": 200, "keyspace": 10, "cache_hit": True, "total": 200})
        self.assertEqual(self.events[-1]["total"], 200)

    def test_gpu_real_job_loop_finishes_target_without_replacing_unit_progress(self):
        plan = replace(self.plan, cpu_only=False)
        runner = HashcatRunner(plan, self.events.append)
        def single(kind, payload, job, provenance):
            runner._progress({"phase_id": payload + ":compute", "current": 40, "total": 100,
                              "eta": "00:00:06", "job_index": runner._job_index})
            return {"exhausted": True}
        with patch.object(runner, "_run_single", side_effect=single):
            self.assertTrue(runner.run()["exhausted"])
        first = next(p for p in self.events if p.get("job_index") == 1)
        self.assertEqual(first["eta"], "00:00:06")
        self.assertEqual(first["target_eta"], "估算中")
        self.assertEqual(self.events[-1]["target_eta"], "00:00:00")
        self.assertEqual((self.events[-1]["current"], self.events[-1]["total"]), (40, 100))


if __name__ == "__main__":
    unittest.main()
