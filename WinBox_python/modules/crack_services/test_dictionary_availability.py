"""字典故障的来源边界、启动确认和队列继续回归；仅临时合成文件。"""

from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch
import unittest
import tempfile
import zipfile

from .dictionary_availability import ProbeRequest, probe_sources, path_key
from .test_crack_queue import CrackQueueFixture
from .hashcat_runner import HashcatPlan
from .native_cpu_runner import NativeCpuRunner
from .test_native_cpu import fixture


class AvailabilityQueueTests(CrackQueueFixture):
    """真实服务和 fake GPU 执行器，确认只在启动前发生一次。"""

    def setUp(self):
        super().setUp()
        self.notices = []
        self.service.taskFinishedNotice.connect(lambda title, text: self.notices.append(text))
        self.confirmations = []
        self.accept = True
        self.service.dictionary_availability.confirmationRequested.connect(self.confirm)
        self.addCleanup(patch.stopall)
        patch("modules.crack_services.dictionary_availability.preflight_sources", side_effect=self.probe).start()

    def probe(self, sources, cancel):
        result = probe_sources(ProbeRequest(tuple(sources)), cancel, lambda _p: None)
        result["roots"] = {}
        return result

    def confirm(self, pending):
        self.confirmations.append(pending)
        self.service.dictionary_availability.decide(pending, self.accept)

    def missing_and_valid(self):
        missing = str(self.root / "missing.txt")
        self.options["dictionaries"].insert(0, {"path": missing, "enabled": True})
        return missing

    def test_missing_then_valid_continues_and_summarizes_once(self):
        self.two_targets()
        missing = self.missing_and_valid()
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertEqual(len(self.args), 2)
        self.assertEqual(len(self.confirmations), 1)
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(self.notices[0].count(missing), 1)
        self.assertEqual({t.status for t in self.service.snapshot.targets}, {"interrupted"})
        self.service._run_after_action.assert_not_called()
        self.assertEqual(len(list(self.root.rglob("dictionary-*.exhausted"))), 2)

    def test_all_missing_refuses_without_launch(self):
        (self.root / "dict.txt").unlink()
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertFalse(self.args)
        self.assertFalse(self.confirmations)
        self.assertTrue(self.service.snapshot.last_error)

    def test_cancel_preflight_starts_no_jobs(self):
        self.missing_and_valid()
        self.accept = False
        self.assertTrue(self.service.start_async(self.options))
        self.finish()
        self.assertFalse(self.args)
        self.assertFalse(self.notices)

    def test_rename_after_preflight_runs_valid_sibling(self):
        second = self.root / "second.txt"
        second.write_bytes(b"incorrect\n")
        self.options["dictionaries"].append({"path": str(second), "enabled": True})
        def rename(sources, cancel):
            report = self.probe(sources, cancel)
            (self.root / "dict.txt").rename(self.root / "moved.txt")
            return report
        with patch("modules.crack_services.dictionary_availability.preflight_sources", side_effect=rename):
            self.assertTrue(self.service.start_async(self.options))
            self.finish()
        self.assertEqual(len(self.args), 1)
        self.assertEqual(self.service.snapshot.targets[0].status, "interrupted")
        self.assertEqual(len(list(self.root.rglob("dictionary-*.exhausted"))), 1)

    def test_repaired_next_start_clears_health(self):
        missing = self.missing_and_valid()
        self.service.start_async(self.options)
        self.finish()
        self.assertIn(path_key(missing), self.service.dictionary_availability.health)
        Path(missing).write_bytes(b"incorrect\n")
        self.service.start_async(self.options)
        self.finish()
        self.assertFalse(self.service.dictionary_availability.health)
        self.assertEqual(self.service.snapshot.targets[0].status, "exhausted")

    def test_checkpoint_denied_is_fatal(self):
        with patch("modules.crack_services.dictionary_completion.DictionaryCompletion.commit", side_effect=PermissionError("checkpoint denied")):
            self.service.start_async(self.options)
            self.finish()
        self.assertEqual(self.service.snapshot.targets[0].status, "failed")
        self.assertFalse(self.service.dictionary_availability.health)
        self.service._run_after_action.assert_not_called()


class AvailabilitySourceTests(unittest.TestCase):
    """原生执行与来源筛选，不启动外部引擎。"""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.hash = self.root / "input.22000"
        self.hash.write_text(fixture(), encoding="ascii")
        self.valid = self.root / "valid.txt"
        self.valid.write_bytes(b"incorrect\n")

    def plan(self, sources):
        return HashcatPlan(hash_file=str(self.hash), dictionaries=tuple(map(str, sources)),
                           cpu_only=True, cpu_threads=1, session_dir=self.root / "session")

    def test_native_missing_source_runs_next_without_false_completion(self):
        plan = self.plan((self.root / "missing.txt", self.valid))
        result = NativeCpuRunner(plan).run()
        self.assertTrue(result["incomplete"], result)
        self.assertFalse(result["exhausted"])
        self.assertEqual(len(list(plan.session_dir.glob("dictionary-*.exhausted"))), 1)

    def test_native_checkpoint_permission_failure_stays_fatal(self):
        plan = self.plan((self.valid,))
        with patch.object(Path, "replace", side_effect=PermissionError("checkpoint denied")):
            result = NativeCpuRunner(plan).run()
        self.assertIn("checkpoint denied", result["error"])
        self.assertFalse(plan.skipped_sources)
        self.assertFalse(list(plan.session_dir.glob("*.exhausted")))

    def test_folder_exclusions_and_disabled_sources(self):
        excluded = self.root / "excluded.txt"
        excluded.write_bytes(b"password\n")
        result = probe_sources(ProbeRequest((
            {"path": str(self.root), "excluded_paths": [str(excluded)]},
            {"path": str(self.root / "missing.txt"), "enabled": False},
        )), Event(), lambda _p: None)
        self.assertEqual(result["paths"], (str(self.valid),))
        self.assertFalse(result["failures"])

    def test_archive_traversal_remains_fatal(self):
        archive = self.root / "unsafe.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("../escape.txt", "incorrect\n")
        plan = self.plan((archive, self.valid))
        result = NativeCpuRunner(plan).run()
        self.assertTrue(result["error"])
        self.assertFalse(plan.skipped_sources)
        self.assertFalse(list(plan.session_dir.glob("*.exhausted")))


if __name__ == "__main__":
    unittest.main()
