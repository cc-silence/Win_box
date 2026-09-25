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


if __name__ == "__main__":
    unittest.main()
