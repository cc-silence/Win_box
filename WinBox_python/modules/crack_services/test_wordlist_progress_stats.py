"""行数统计必须轻量、可恢复，重拆分区不能重复累计。"""

from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

from . import wordlist_operations as engine
from . import wordlist_partition_input as intake
from . import wordlist_partition_worker as leaf
from .wordlist_progress_stats import PartitionLineStatistics, format_line_statistics
from .wordlist_resume import inspect_checkpoint
from . import wordlist_compare as compare
from .wordlist_compare_store import line_statistics


class LineStatisticsTests(unittest.TestCase):
    def test_compare_filter_count_excludes_reference_duplicates_and_bad_encoding(self):
        state = dict(phase="read", counts=dict(input_lines=10, output_lines=3,
            filtered_lines=2, skipped_lines=1, reference_lines=100000))
        self.assertEqual(format_line_statistics(line_statistics(state)),
                         "已读取 10 行；暂计保留 3 行；规则过滤 2 行")
        state["phase"] = "ready"
        state["counts"]["filtered_lines"] = 12345
        self.assertIn("规则过滤 12,345 行", format_line_statistics(line_statistics(state)))
        state["counts"].pop("filtered_lines")
        self.assertIn("规则过滤 0 行", format_line_statistics(line_statistics(state)))

    def test_compare_live_pause_restore_and_finish_show_the_same_filter_count(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            reference, target = root / "reference.txt", root / "target.txt"
            reference.write_bytes("reference0\nshort\n汉字password\n".encode())
            target.write_bytes("short\n汉字pass123\nabcdefgh\nabcdefgh\n".encode() * 5 + b"\xff\nlastgood\n")
            request = engine.WordlistRequest("compare", (str(reference),), str(root / "out"),
                targets=(str(target),), filter_length=True, filter_chinese=True,
                compare_inner_dedup=True, memory_mb=16,
                resume_dir=str(root / "out" / (".wordlist-resume-" + "a" * 32)))
            stopped = Event()
            values = []
            def callback(value):
                values.append(value)
                if value.get("phase") == "对比并保存结果" and "规则过滤 2 行" in value["detail"]:
                    stopped.set()
            report = engine._Control.report
            def unthrottled(control, *args, **kwargs):
                control.last = float("-inf")
                return report(control, *args, **kwargs)
            with patch.object(compare, "_BATCH_ROWS", 4), \
                    patch.object(engine._Control, "report", unthrottled), self.assertRaises(engine.WordlistCancelled):
                engine.run_wordlist_operation(request, stopped, callback)
            reading_reference = [row for row in values if row.get("phase") == "读取参考"]
            self.assertTrue(reading_reference)
            self.assertTrue(all("规则过滤 0 行" in row["detail"] for row in reading_reference))
            with patch.object(compare, "raw_records", side_effect=AssertionError("no rescan")):
                saved = inspect_checkpoint(request)["line_statistics"]
            self.assertEqual((saved["input_lines"], saved["filtered_lines"]), (4, 2))
            self.assertIn("规则过滤 2 行", format_line_statistics(saved))
            resumed = []
            result = engine.run_wordlist_operation(request, None, resumed.append)
            self.assertEqual(result["filtered_lines"], 10)
            self.assertEqual(result["skipped_lines"], 1)
            self.assertEqual(result["duplicate_lines"], 9)
            self.assertEqual(Path(result["files"][0]).read_bytes(), b"abcdefgh\nlastgood\n")
            final = [row for row in resumed if row.get("phase") == "完成"][-1]
            self.assertIn("规则过滤 10 行", final["detail"])
            self.assertIn("规则过滤 10 行", format_line_statistics(inspect_checkpoint(request)["line_statistics"]))

    def test_active_completed_and_split_are_not_double_counted(self):
        state = dict(phase="dedup", counts=dict(input_lines=100),
                     jobs=[dict(result=dict(kept={"0": 5, "1": 2}))])
        stats = PartitionLineStatistics(state)
        parent, sibling, child = dict(id="a"), dict(id="b"), dict(id="a-00")
        stats.update(parent, dict(activity="dedup", kept=20))
        stats.update(sibling, dict(activity="write", kept=10))
        self.assertEqual(stats.snapshot()["kept_lines"], 37)
        self.assertEqual(stats.snapshot()["kept_scope"], "provisional")
        stats.update(parent, dict(activity="split"))
        stats.update(parent, dict(activity="checkpoint", kept=None))
        self.assertEqual(stats.snapshot()["kept_lines"], 17)
        stats.finish(parent, dict(children=[child]))
        stats.update(child, dict(activity="dedup", kept=18))
        stats.finish(child, dict(kept={"0": 18}))
        stats.finish(sibling, dict(kept={"1": 10}))
        self.assertEqual(stats.snapshot()["kept_lines"], 35)
        self.assertEqual(stats.snapshot()["kept_scope"], "confirmed")
        self.assertFalse(stats.active)
        state["phase"] = "write"
        self.assertEqual(stats.snapshot()["kept_scope"], "final")

    def test_statistics_only_collected_after_progress_throttle(self):
        values = []
        control = engine._Control(engine.WordlistRequest("auto", ()), None, values.append)
        control.line_statistics = Mock(return_value=dict(input_lines=1200, kept_lines=None))
        with patch.object(engine.time, "monotonic", return_value=control.started + 1):
            for _ in range(10000):
                control.report("准备分区", 100, 10000)
        control.line_statistics.assert_called_once()
        self.assertEqual(len(values), 1)
        self.assertIn("已读取 1,200 行；保留数待去重", values[0]["detail"])
        self.assertTrue(values[0]["detail"].splitlines()[-1].startswith("耗时 "))

    def test_real_pipeline_counts_exclude_duplicate_files_and_finish_exactly(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first, copy = root / "a.txt", root / "copy.txt"
            data = b"".join(f"password{i:08d}\n".encode() for i in range(10000))
            first.write_bytes(data + data + b"short\n")
            copy.write_bytes(first.read_bytes())
            request = engine.WordlistRequest("auto", (str(first), str(copy)), str(root / "out"),
                memory_mb=16, filter_length=True,
                resume_dir=str(root / "out" / (".wordlist-resume-" + "a" * 32)))
            values, clock = [], [100.0]
            original = intake.raw_records
            original_parts = leaf.records

            def timed_parts(*args):
                clock[0] += 1
                yield from original_parts(*args)

            def timed_rows(*args):
                for number, row in enumerate(original(*args), 1):
                    if number % 8192 == 0:
                        clock[0] += 1
                    yield row

            with patch.object(engine.time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(intake, "raw_records", timed_rows), \
                    patch.object(leaf, "records", timed_parts):
                result = engine.run_wordlist_operation(request, None, values.append)
            details = [row["detail"] for row in values if "detail" in row]
            self.assertTrue(any("已读取 8,192 行" in text for text in details))
            self.assertTrue(any("暂计保留" in text for text in details))
            self.assertIn("已读取 20,001 行；保留 10,000 行", details[-1])
            self.assertEqual(result["duplicate_files"], 1)
            self.assertEqual(result["input_lines"], 20001)
            self.assertEqual(result["output_lines"], 10000)

    def test_paused_input_restores_saved_counts_without_recounting(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "a.txt"
            source.write_bytes(b"password\n" * 100)
            request = engine.WordlistRequest("auto", (str(source),), str(root / "out"),
                memory_mb=16, resume_dir=str(root / "out" / (".wordlist-resume-" + "a" * 32)))
            event = Event()
            original = intake.raw_records

            def paused_rows(*args):
                for number, row in enumerate(original(*args), 1):
                    if number == 20:
                        event.set()
                    yield row

            with patch.object(intake, "raw_records", paused_rows), self.assertRaises(engine.WordlistCancelled):
                engine.run_wordlist_operation(request, event, None)
            with patch.object(intake, "raw_records", side_effect=AssertionError("no rescan")):
                counts = inspect_checkpoint(request)["line_statistics"]
            self.assertEqual(counts["input_lines"], 19)
            self.assertIsNone(counts["kept_lines"])
            self.assertIn("保留数待去重", format_line_statistics(counts))


if __name__ == "__main__":
    unittest.main()
