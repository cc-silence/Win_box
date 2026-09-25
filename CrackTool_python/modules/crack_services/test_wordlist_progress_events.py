"""文件完成事件、整批百分比和有界邮箱的定向回归。"""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from .wordlist_operations import WordlistRequest, run_wordlist_operation
from .wordlist_resume import _run_resumable as run_legacy
from .wordlist_tools_service import WordlistToolsService, _WordlistWorker, _log_dedup_results, _log_dedup_stages


class WordlistProgressEventTests(unittest.TestCase):
    def test_short_stages_survive_throttle_and_mailbox_without_repeated_logs(self):
        from .wordlist_operations import _Control
        request = WordlistRequest("auto", ())
        worker = _WordlistWorker(request, None)
        values = []
        phases = ("校验输入", "文件去重", "准备分区", "分区去重", "保存结果", "完成")
        with patch("modules.crack_services.wordlist_operations.time.monotonic", return_value=1):
            control = _Control(request, None, values.append)
            for phase in phases:
                if phase == "准备分区":
                    control.begin_eta(phase, 2)
                    continue
                control.report(phase, 1, 2, "working")
        self.assertEqual(len(values), 2)
        self.assertEqual(values[-1]["stages"], phases)
        for value in values:
            worker._deliver_progress(value)
        service = SimpleNamespace(log=Mock())
        _log_dedup_stages(service, worker, worker.take_progress())
        _log_dedup_stages(service, worker, worker.take_progress())
        self.assertEqual(service.log.call_count, 5)
        self.assertFalse(any("完成" in call.args[0] for call in service.log.call_args_list
                             if "尚未完成" not in call.args[0]))
        self.assertFalse(any("working" in call.args[0] for call in service.log.call_args_list))

    def test_elapsed_occupies_its_own_line_with_changing_file_details(self):
        from .wordlist_operations import _Control
        for has_eta in (False, True):
            for detail in ("", "a.txt", "long-filename-" * 20 + ".txt"):
                with self.subTest(has_eta=has_eta, detail=detail):
                    values = []
                    with patch("modules.crack_services.wordlist_operations.time.monotonic", return_value=0):
                        control = _Control(WordlistRequest("auto", ()), None, values.append)
                        if has_eta:
                            control.begin_eta("去重中", 100)
                    with patch("modules.crack_services.wordlist_operations.time.monotonic", return_value=3661):
                        control.report("去重中", 50, 100, detail, eta_current=50)
                    lines = values[-1]["detail"].splitlines()
                    self.assertEqual(lines[-1], "耗时 1 时 1 分 1 秒")
                    self.assertFalse(any("耗时" in line for line in lines[:-1]))
                    if detail:
                        self.assertIn(detail, lines[:-1])
                    if has_eta:
                        self.assertIn("剩余约", lines[0])

    def test_file_events_follow_commit_and_batch_progress_never_restarts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            large, copy, small = (root / name for name in ("large.txt", "copy.txt", "small.txt"))
            large.write_bytes(b"".join(f"large-{index:08d}\n".encode() for index in range(20000)))
            copy.write_bytes(large.read_bytes())
            small.write_bytes(b"small-password\n" * 10000)
            output = root / "out"
            stage = output / (".wordlist-resume-" + uuid.uuid4().hex)
            request = WordlistRequest("auto", tuple(map(str, (large, copy, small))), str(output), resume_dir=str(stage))
            values, events = [], []
            def progress(payload):
                if payload.get("phase") == "去重中":
                    values.append((payload["current"], payload["total"]))
                if "source_result" in payload:
                    row = payload["source_result"]
                    with closing(sqlite3.connect(stage / "progress.sqlite")) as db:
                        saved = json.loads(db.execute("SELECT value FROM state").fetchone()[0])
                    self.assertEqual(saved["source"], row["ordinal"])
                    self.assertEqual(saved["offset"], 0)
                    events.append(row)
            result = run_legacy(request, None, progress)
            self.assertEqual([row["source"] for row in events], [str(large), str(small)])
            self.assertEqual([row["lines"] for row in events], [20000, 10000])
            self.assertEqual(result["duplicate_files"], 1)
            total = large.stat().st_size + small.stat().st_size
            self.assertEqual({value[1] for value in values}, {total})
            self.assertEqual([value[0] for value in values], sorted(value[0] for value in values))
            self.assertEqual(values[-1], (total, total))
            self.assertTrue(any(0 < value[0] < total for value in values))

    def test_mailbox_keeps_each_completion_once_but_progress_does_not_log(self):
        request = WordlistRequest("auto", ())
        worker = _WordlistWorker(request, None)
        service = SimpleNamespace(_worker=worker, _snapshot={"state": "running"}, _running_title="去重中",
            snapshot={}, log=Mock(), snapshotChanged=Mock())
        with patch("modules.crack_services.wordlist_tools_service.time.monotonic", return_value=1):
            for index in range(50):
                worker._deliver_progress(dict(phase="去重中", current=index, total=50, detail="working"))
                WordlistToolsService._on_progress(service, worker, None)
            service.log.assert_called_once_with("任务阶段：去重中。")
            service.log.reset_mock()
            for index in range(100):
                worker._deliver_progress(dict(source_result=dict(event="dedup_committed", source_index=index,
                    source=f"file-{index}.txt", ordinal=index + 1, total=100, lines=10, kept=5)))
            payload = worker.take_progress()
        self.assertEqual(payload["current"], 49)
        self.assertEqual(len(payload["source_results"]), 100)
        _log_dedup_results(service, payload)
        _log_dedup_results(service, worker.take_progress())
        self.assertEqual(service.log.call_count, 100)
        self.assertEqual(service.snapshotChanged.emit.call_count, 50)

    def test_failed_checkpoint_does_not_claim_file_completed(self):
        from .wordlist_entry_store import SerialEntries
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.txt"
            source.write_bytes(b"password\n")
            output = root / "out"
            request = WordlistRequest("auto", (str(source),), str(output),
                resume_dir=str(output / (".wordlist-resume-" + uuid.uuid4().hex)))
            def prepare(store, state):
                if state["source"]:
                    raise OSError("simulated checkpoint failure")
            messages = []
            with patch.object(SerialEntries, "prepare", prepare), self.assertRaises(OSError):
                run_legacy(request, None, messages.append)
            self.assertFalse(any("source_result" in value for value in messages))


if __name__ == "__main__":
    unittest.main()
