"""CPU 检查点占用与双写失败回归；只计算合成候选，不运行外部进程。"""

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from .native_cpu_runner import NativeCpuRunner
from . import test_native_cpu as cpu_fixtures


class CpuCheckpointTests(unittest.TestCase):
    """复用临时输入夹具，验证完整批次的恢复偏移及无漏行。"""

    setUp = cpu_fixtures.NativeCpuTests.setUp
    tearDown = cpu_fixtures.NativeCpuTests.tearDown

    @unittest.skipUnless(os.name == "nt", "Windows file sharing semantics")
    def test_locked_primary_uses_recovery_and_resumes_without_skipping(self):
        self.plan.cpu_threads = 1
        candidates = [f"wrong-{i:03d}".encode() for i in range(12)]
        self.dictionary.write_bytes(b"\n".join(candidates) + b"\n")
        verified, handles = [], []
        def verify(candidate, _records):
            verified.append(candidate)
            if len(verified) == 5:
                primary = next(self.plan.session_dir.glob("cpu-*.json"))
                handles.append(primary.open("rb"))
            if len(verified) == 8:
                self.runner.request_stop()
            return False
        try:
            with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify), \
                    patch("modules.platform_services.windows_compute_host.cpu_model_name", return_value="test"):
                result = self.runner.run()
            self.assertTrue(result["cancelled"], result)
            primary = next(p for p in self.plan.session_dir.glob("cpu-*.json") if ".recovery." not in p.name)
            recovery = primary.with_suffix(".recovery.json")
            self.assertEqual(json.loads(primary.read_text())["checked"], 4)
            self.assertEqual(json.loads(recovery.read_text())["checked"], 8)
            verified.clear()
            def remaining(candidate, _records):
                verified.append(candidate)
                return False
            with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=remaining), \
                    patch("modules.platform_services.windows_compute_host.cpu_model_name", return_value="test"):
                self.assertTrue(NativeCpuRunner(self.plan).run()["exhausted"])
            self.assertEqual(verified, candidates[8:])
            self.assertEqual(json.loads(recovery.read_text())["checked"], 12)
            self.assertFalse(list(self.plan.session_dir.glob("*.tmp")))
        finally:
            for handle in handles:
                handle.close()

    def test_primary_error_reason_is_visible_without_repeated_batch_warnings(self):
        self.plan.cpu_threads = 1
        self.dictionary.write_bytes(b"incorrect\n" * 16)
        original = Path.replace
        def replace_file(path, target):
            if Path(target).name.startswith("cpu-") and ".recovery." not in Path(target).name:
                raise PermissionError(13, "checkpoint access denied")
            return original(path, target)
        with patch.object(Path, "replace", replace_file), \
                patch("modules.crack_services.native_cpu_runner.verify_candidate", return_value=False), \
                patch("modules.platform_services.windows_compute_host.cpu_model_name", return_value="test"):
            result = self.runner.run()
        self.assertTrue(result["exhausted"], result)
        warnings = [text for text in self.messages if "主CPU 检查点" in text]
        self.assertEqual(len(warnings), 1)
        self.assertIn("错误码 13", warnings[0])
        self.assertIn("checkpoint access denied", warnings[0])

    def test_both_slots_denied_preserves_old_checkpoint_and_replays_uncommitted_batch(self):
        self.plan.cpu_threads = 1
        candidates = [f"wrong-{i:03d}".encode() for i in range(12)]
        self.dictionary.write_bytes(b"\n".join(candidates) + b"\n")
        original = Path.replace
        def replace_file(path, target):
            if Path(target).name.startswith("cpu-"):
                data = json.loads(path.read_text())
                if data["checked"] > 4:
                    raise PermissionError("both CPU slots held")
            return original(path, target)
        with patch.object(Path, "replace", replace_file), \
                patch("modules.crack_services.cpu_checkpoint.CpuCheckpoint.INTERVAL_SECONDS", 0), \
                patch("modules.crack_services.native_cpu_runner.verify_candidate", return_value=False), \
                patch("modules.platform_services.windows_compute_host.cpu_model_name", return_value="test"):
            result = self.runner.run()
        self.assertTrue(result["error"])
        self.assertFalse(result["retry_allowed"])
        self.assertFalse(result["exhausted"])
        checkpoint = next(self.plan.session_dir.glob("cpu-*.json"))
        self.assertEqual(json.loads(checkpoint.read_text())["checked"], 4)
        verified = []
        def verify(candidate, _records):
            verified.append(candidate)
            return False
        with patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify), \
                patch("modules.platform_services.windows_compute_host.cpu_model_name", return_value="test"):
            self.assertTrue(NativeCpuRunner(self.plan).run()["exhausted"])
        self.assertEqual(verified, candidates[4:])
        self.assertFalse(list(self.plan.session_dir.glob("*.tmp")))

    def test_short_line_heavy_dictionary_coalesces_176_batches_to_two_commits(self):
        from .atomic_json import AtomicJsonSnapshots
        self.plan.cpu_threads = 3
        self.dictionary.write_bytes(b"short\n" * 1883 + b"incorrect\n" * 224)
        original = AtomicJsonSnapshots.save
        with patch.object(AtomicJsonSnapshots, "save", autospec=True, side_effect=original) as save, \
                patch("modules.crack_services.native_cpu_runner.time.monotonic", return_value=100), \
                patch("modules.crack_services.native_cpu_runner.verify_candidate", return_value=False) as verify, \
                patch("modules.platform_services.windows_compute_host.cpu_model_name", return_value="test"):
            result = self.runner.run()
        self.assertTrue(result["exhausted"], result)
        self.assertEqual(save.call_count, 2)
        self.assertEqual(verify.call_count, 224)
        primary = next(self.plan.session_dir.glob("cpu-*.json"))
        saved = json.loads(primary.read_text())
        self.assertEqual((saved["checked"], saved["skipped"], saved["offset"]),
                         (224, 1883, self.dictionary.stat().st_size))
        self.assertFalse(list(self.plan.session_dir.glob("*.tmp")))
        self.assertFalse(list(self.plan.session_dir.glob("*.recovery.json")))

    def test_pending_safe_batch_flushed_when_next_batch_fails(self):
        self.plan.cpu_threads = 1
        self.dictionary.write_bytes(b"incorrect\n" * 8 + b"$HEX[zz]\n")
        with patch("modules.crack_services.native_cpu_runner.time.monotonic", return_value=100), \
                patch("modules.crack_services.native_cpu_runner.verify_candidate", return_value=False), \
                patch("modules.platform_services.windows_compute_host.cpu_model_name", return_value="test"):
            result = self.runner.run()
        self.assertTrue(result["error"])
        primary = next(self.plan.session_dir.glob("cpu-*.json"))
        self.assertEqual(json.loads(primary.read_text())["checked"], 8)

    def test_stop_flush_failure_is_reported_and_not_retried(self):
        from .atomic_json import AtomicJsonSnapshots
        self.plan.cpu_threads = 1
        self.dictionary.write_bytes(b"incorrect\n" * 12)
        seen = []
        def verify(*_args):
            seen.append(1)
            if len(seen) == 8:
                self.runner.request_stop()
            return False
        original = AtomicJsonSnapshots.save
        def save(store, data):
            if data["checked"] == 8:
                raise PermissionError(5, "stop checkpoint denied")
            return original(store, data)
        with patch.object(AtomicJsonSnapshots, "save", autospec=True, side_effect=save) as writes, \
                patch("modules.crack_services.native_cpu_runner.time.monotonic", return_value=100), \
                patch("modules.crack_services.native_cpu_runner.verify_candidate", side_effect=verify), \
                patch("modules.platform_services.windows_compute_host.cpu_model_name", return_value="test"):
            result = self.runner.run()
        self.assertIn("stop checkpoint denied", result["error"])
        self.assertFalse(result["retry_allowed"])
        self.assertEqual(writes.call_count, 2)
        primary = next(self.plan.session_dir.glob("cpu-*.json"))
        self.assertEqual(json.loads(primary.read_text())["checked"], 4)


class CpuCheckpointPolicyTests(unittest.TestCase):
    def test_deadline_and_boundary_flush_only_save_latest_safe_state(self):
        from .cpu_checkpoint import CpuCheckpoint
        writes, clock = [], [0.0]
        writer = CpuCheckpoint(writes.append, lambda: clock[0])
        writer.update({"offset": 4})
        clock[0] = 1.9
        writer.update({"offset": 8})
        self.assertEqual(writes, [{"offset": 4}])
        clock[0] = 2.0
        writer.update({"offset": 12})
        writer.update({"offset": 16})
        writer.flush()
        writer.flush()
        self.assertEqual(writes, [{"offset": 4}, {"offset": 12}, {"offset": 16}])

    def test_no_background_write_or_retry_after_failure(self):
        from .cpu_checkpoint import CpuCheckpoint
        writes = []
        def save(data):
            writes.append(data)
            raise PermissionError("injected")
        writer = CpuCheckpoint(save)
        with self.assertRaises(PermissionError):
            writer.update({"offset": 4})
        writer.flush()
        self.assertEqual(writes, [{"offset": 4}])


if __name__ == "__main__":
    unittest.main()
