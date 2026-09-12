"""剩余计算时间的确定性账本、真实惰性清单和运行器接线回归。"""

import os
import tempfile
import unittest
import zipfile
from collections import deque
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

from .dictionary_completion import DictionaryCompletion
from .hashcat_runner import HashcatPlan, HashcatRunner
from .native_cpu_runner import NativeCpuRunner
from .remaining_time import RemainingTime


class RemainingTimeTests(unittest.TestCase):
    """只在临时目录运行，不启动外部引擎。"""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.target = self.root / "target.22000"
        self.target.write_bytes(b"target")
        self.files = (self.root / "a.txt", self.root / "b.txt")
        for path in self.files:
            path.write_bytes(b"incorrect\n" * 8)
        self.plan = HashcatPlan(hash_file=str(self.target), dictionaries=tuple(map(str, self.files)),
                                session_dir=self.root / "session")
        self.events = []
        self.now = 0.0

    def provenance(self, index):
        return (os.path.normcase(str(self.files[index - 1].resolve())), "")

    def ledger(self, plan=None):
        result = RemainingTime(plan or self.plan, self.events.append, Event(), lambda: self.now)
        result.prepare()
        return result

    def sample(self, ledger, count, total=100, phase="job:compute", **extra):
        ledger.progress(dict(phase_id=phase, current=count, total=total, **extra))

    def seed_second(self):
        ledger = self.ledger()
        ledger.begin(2, self.provenance(2))
        self.sample(ledger, 200, 200)
        ledger.completed()

    def test_known_counts_sum_to_25_and_target_isolation(self):
        self.seed_second()
        ledger = self.ledger()
        ledger.begin(1, self.provenance(1))
        self.sample(ledger, 0)
        self.now = 5
        self.sample(ledger, 50)
        self.assertEqual(self.events[-1]["target_eta"], "00:00:25")
        self.assertEqual((self.events[-1]["current"], self.events[-1]["total"]), (50, 100))
        other = self.root / "other.22000"
        other.write_bytes(b"another target")
        other_ledger = self.ledger(replace(self.plan, hash_file=str(other)))
        other_ledger.begin(1, self.provenance(1))
        self.sample(other_ledger, 50, eta="00:00:05")
        self.assertEqual(self.events[-1]["target_eta"], "估算中")

    def test_unknown_future_and_last_dictionary_estimate(self):
        ledger = self.ledger()
        ledger.begin(1, self.provenance(1))
        self.sample(ledger, 50, eta="00:00:05")
        self.assertEqual(self.events[-1]["target_eta"], "估算中")
        self.assertIn("00:00:05", self.events[-1]["detail"])
        self.assertIn("初始化时间未计入", self.events[-1]["detail"])
        ledger.completed()
        ledger.begin(2, self.provenance(2))
        self.sample(ledger, 50, eta="00:00:05")
        self.assertEqual(self.events[-1]["target_eta"], "00:00:05")

    def test_completed_measurements_aggregate_without_pause_or_prepare(self):
        ledger = self.ledger()
        ledger.begin(1, self.provenance(1))
        self.sample(ledger, 0)
        self.now = 10
        self.sample(ledger, 100)
        ledger.completed()
        self.now = 100
        ledger.begin(2, self.provenance(2))
        self.sample(ledger, 50, 200, "next:prepare")
        self.sample(ledger, 50, 200, "next:compute")
        self.now = 105
        self.sample(ledger, 100, 200, "next:compute")
        ledger.progress({"paused": True})
        self.now = 1000
        ledger.progress({"paused": False})
        self.sample(ledger, 100, 200, "next:compute")
        self.now = 1005
        self.sample(ledger, 150, 200, "next:compute")
        self.assertEqual((ledger.measured_work, ledger.measured_seconds, ledger.rate), (200, 20, 10))
        self.assertEqual(self.events[-1]["target_eta"], "00:00:05")
        self.sample(ledger, 0, 0, "")
        self.assertEqual(self.events[-1]["target_eta"], "估算中")

    def test_completed_marker_precedes_metadata_and_no_content_scan(self):
        DictionaryCompletion(self.plan, self.provenance(2)).commit()
        self.files[1].unlink()
        original = Path.open
        def checked_open(path, *args, **kwargs):
            self.assertNotEqual(path.suffix, ".txt")
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", checked_open):
            ledger = self.ledger()
        ledger.begin(1, self.provenance(1))
        self.sample(ledger, 50, eta="00:00:05")
        self.assertEqual(self.events[-1]["target_eta"], "00:00:05")

    def test_lazy_archive_inventory_last_member_and_no_all_extract(self):
        archive = self.root / "words.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("a.txt", "incorrect\n")
            output.writestr("nested/b.txt", "incorrect\n")
        plan = replace(self.plan, dictionaries=(str(archive),))
        ledger = self.ledger(plan)
        self.assertFalse(plan.session_dir.exists())
        jobs = plan.iter_jobs(ledger.cancel, ledger.progress)
        first = next(jobs)
        self.assertEqual(len(ledger.pending), 2)
        ledger.begin(first[2], first[4])
        self.sample(ledger, 50, eta="00:00:05")
        self.assertEqual(self.events[-1]["target_eta"], "估算中")
        ledger.completed()
        second = next(jobs)
        ledger.begin(second[2], second[4])
        self.sample(ledger, 50, eta="00:00:05")
        self.assertEqual(self.events[-1]["target_eta"], "00:00:05")
        ledger.completed()
        self.assertEqual(list(jobs), [])
        ledger.finished()
        self.assertEqual(self.events[-1]["target_eta"], "00:00:00")

    def test_mask_unknown_and_zero_requires_confirmation(self):
        ledger = self.ledger(replace(self.plan, dictionaries=(str(self.files[0]),), mask="?d?d"))
        ledger.begin(1, self.provenance(1))
        self.sample(ledger, 100, eta="00:00:00")
        ledger.completed()
        self.assertEqual(self.events[-1]["target_eta"], "估算中")
        ledger.begin(2)
        self.sample(ledger, 100, eta="00:00:00")
        self.assertEqual(self.events[-1]["target_eta"], "估算中")
        ledger.cancel.set()
        with self.assertRaises(InterruptedError):
            ledger.finished()
        self.assertNotEqual(self.events[-1]["target_eta"], "00:00:00")

    def test_metadata_words_not_confused_with_status_keyspace(self):
        ledger = self.ledger()
        ledger.begin(2, self.provenance(2))
        runner = HashcatRunner(self.plan, ledger.progress)
        runner._block, runner._recent_lines = {}, deque(maxlen=200)
        runner._last_emit = 0
        for line in ("Dictionary cache hit:", "* Words.....: 10", "* Bytes.....: 80",
                     "* Keyspace..: 10", "Progress.........: 100/200"):
            runner._parse_status_line(line, "sample")
        ledger.completed()
        stats = self.plan.eta_stats[ledger.keys[(2, "")]]
        self.assertEqual((stats["words"], stats["keyspace"], stats["count"]), (10, 10, 200))

    def test_unknown_zero_status_is_not_cached_as_count(self):
        ledger = self.ledger()
        ledger.begin(1, self.provenance(1))
        self.sample(ledger, 0, 0)
        ledger.completed()
        self.assertFalse(self.plan.eta_stats)

    def test_cached_count_invalidates_on_source_and_backend_change(self):
        self.seed_second()
        for plan in (replace(self.plan, cpu_only=True), replace(self.plan, device_ids=("2",)),
                     replace(self.plan, workload=1)):
            self.assertIsNone(self.ledger(plan).pending[(2, "")])
        self.files[1].write_bytes(b"changed source")
        self.assertIsNone(self.ledger().pending[(2, "")])

    def test_resume_offset_not_counted_as_new_work_and_fragments_not_samples(self):
        ledger = self.ledger(replace(self.plan, dictionaries=(str(self.files[0]),)))
        ledger.begin(1, self.provenance(1))
        self.sample(ledger, 500, 1000)
        self.now = 10
        self.sample(ledger, 600, 1000)
        self.assertEqual(ledger.measured_work, 100)
        self.now = 20
        ledger.progress({"phase_id": "job:compute", "temperature": "50 C"})
        self.assertEqual(ledger.measured_seconds, 10)
        self.assertEqual(self.events[-1]["target_eta"], "00:00:40")

    def test_cpu_pause_elapsed_excluded_from_current_dictionary_report(self):
        from .test_native_cpu import fixture
        self.target.write_text(fixture(), encoding="ascii")
        plan = replace(self.plan, dictionaries=(str(self.files[0]),), cpu_only=True, cpu_threads=1)
        runner = NativeCpuRunner(plan, self.events.append)
        with patch("modules.crack_services.native_cpu_runner.time.monotonic", return_value=100) as clock:
            def verify(*_):
                clock.return_value += 1
                return False
            original_checkpoint = runner._checkpoint
            calls = 0
            def checkpoint():
                nonlocal calls
                calls += 1
                if calls == 2:
                    runner._progress({"paused": True})
                    clock.return_value += 100
                    runner._paused_seconds += 100
                    runner._progress({"paused": False})
                original_checkpoint()
            with patch.object(runner, "_checkpoint", side_effect=checkpoint), \
                    patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify):
                self.assertTrue(runner.run()["exhausted"])
        measured = [p for p in self.events if p.get("checked", 0) > 0]
        self.assertTrue(measured)
        self.assertTrue(all(p["average_speed"] == 1 for p in measured))

    def test_real_runner_loop_error_and_cancel_never_finalize(self):
        for outcome in ({"error": "test error"}, {"cancelled": True}):
            events = []
            runner = HashcatRunner(replace(self.plan, dictionaries=(str(self.files[0]),)), events.append)
            def run_single(*_):
                runner._progress({"phase_id": "job:compute", "current": 100, "total": 100, "eta": "00:00:00"})
                return outcome
            with patch.object(runner, "_run_single", side_effect=run_single):
                result = runner.run()
            self.assertTrue(result.get("error") or result.get("cancelled"))
            self.assertFalse(any(p.get("target_eta") == "00:00:00" for p in events))

    def test_cpu_real_progress_cache_resume_and_no_future_byte_extrapolation(self):
        from .test_native_cpu import fixture
        self.target.write_text(fixture(), encoding="ascii")
        plan = replace(self.plan, cpu_only=True, cpu_threads=1)
        with patch("modules.crack_services.native_cpu_runner.time.monotonic", return_value=100) as clock:
            def verify(*_):
                clock.return_value += 1
                return False
            with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify), \
                    patch("modules.platform_services.windows_compute_host.cpu_model_name", return_value="test CPU"):
                result = NativeCpuRunner(plan, self.events.append).run()
        self.assertTrue(result.get("exhausted"), result)
        first = next(p for p in self.events if p.get("job_index") == 1 and p.get("current") == 40)
        self.assertEqual(first["target_eta"], "估算中")
        self.assertEqual(first["eta"], "00:00:04")
        self.assertEqual(first["average_speed"], 1)
        self.assertEqual(sorted(s["count"] for s in plan.eta_stats.values()), [8, 8])
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=AssertionError("must skip")):
            self.assertTrue(NativeCpuRunner(plan).run()["exhausted"])
        self.assertEqual(self.events[-1]["target_eta"], "00:00:00")


if __name__ == "__main__":
    unittest.main()
