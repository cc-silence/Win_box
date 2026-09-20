"""累计运行时间与长分区子阶段的定向回归；只使用临时合成文件和可控时钟。"""

from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
import uuid

from . import wordlist_operations as engine
from . import wordlist_partition_input as intake
from . import wordlist_partition_output as output
from . import wordlist_partition_worker as leaf
from . import wordlist_resume as legacy


class ElapsedActivityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "source.txt"
        self.path.write_bytes(b"abcdefgh\n" * 100)

    def request(self):
        target = self.root / uuid.uuid4().hex
        return engine.WordlistRequest("auto", (str(self.path),), str(target), memory_mb=16,
            save_removed=True, resume_dir=str(target / (".wordlist-resume-" + uuid.uuid4().hex)))

    def test_control_restores_elapsed_without_changing_deadline_or_eta_clock(self):
        values = []
        with patch.object(engine.time, "monotonic", return_value=100):
            control = engine._Control(self.request(), None, values.append)
            control.elapsed_before = 3661
            control.begin_eta("分区去重", 100)
        with patch.object(engine.time, "monotonic", return_value=105):
            control.report("分区去重", 50, 100, eta_current=50)
            self.assertEqual(control.elapsed_seconds, 3666)
        self.assertIn("剩余约 0 时 0 分 5 秒", values[-1]["detail"])
        self.assertTrue(values[-1]["detail"].endswith("耗时 1 时 1 分 6 秒"))

    def test_each_stage_and_legacy_keep_elapsed_across_restart(self):
        for module, name, operation in ((intake, "raw_records", engine.run_wordlist_operation),
                (leaf, "records", engine.run_wordlist_operation),
                (output, "records", engine.run_wordlist_operation),
                (legacy, "raw_records", legacy._run_resumable)):
            with self.subTest(stage=module.__name__):
                request = self.request()
                clock = [100.0]
                event = Event()
                original = getattr(module, name)

                def pause_rows(*args):
                    for index, row in enumerate(original(*args), 1):
                        if index == 3:
                            clock[0] += 7
                            event.set()
                        yield row

                with patch.object(engine.time, "monotonic", side_effect=lambda: clock[0]), \
                        patch.object(module, name, pause_rows), self.assertRaises(engine.WordlistCancelled):
                    operation(request, event, None)
                self.assertEqual(legacy.inspect_checkpoint(request)["elapsed_seconds"], 7)
                clock[0] = 100000.0
                advanced = False

                def resume_rows(*args):
                    nonlocal advanced
                    for row in original(*args):
                        if not advanced:
                            clock[0] += 5
                            advanced = True
                        yield row

                values = []
                with patch.object(engine.time, "monotonic", side_effect=lambda: clock[0]), \
                        patch.object(module, name, resume_rows):
                    result = operation(request, None, values.append)
                self.assertTrue(advanced)
                self.assertEqual(result["elapsed_seconds"], 12)
                self.assertTrue(values[-1].get("source_result") or values[-1].get("phase"))
                details = [value["detail"] for value in values if "detail" in value]
                self.assertTrue(any(text.endswith("耗时 0 时 0 分 12 秒") for text in details))
                self.assertEqual(result["output_lines"], 1)
                self.assertEqual(result["input_lines"], 100)

    def test_split_reports_real_bytes_without_counting_them_as_dedup(self):
        stage = self.root / "split"
        stage.mkdir()
        path = stage / "input.bin"
        with path.open("wb") as stream:
            for index in range(20000):
                leaf.write_record(stream, 0, f"password{index}".encode())
        job = dict(id="0000", path="input.bin", size=path.stat().st_size, depth=0)
        clock = [0.0]
        original = leaf.records

        def slow_rows(*args):
            for index, row in enumerate(original(*args), 1):
                if index % 8192 == 0:
                    clock[0] += 1
                yield row

        values = []
        opens = []
        original_open = Path.open

        def counted_open(path, mode="r", *args, **kwargs):
            if mode == "ab":
                opens.append(path)
            return original_open(path, mode, *args, **kwargs)

        with patch.object(engine.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(leaf, "records", slow_rows), patch.object(Path, "open", counted_open):
            control = engine._Control(self.request(), None, values.append)
            result = leaf.split_partition(stage, job, control)
        updates = [row for row in values if row["activity"] == "split"]
        self.assertGreaterEqual(len(updates), 3)
        self.assertGreater(updates[-1]["current"], updates[0]["current"])
        self.assertTrue(all(row["offset"] == 0 for row in updates))
        self.assertEqual(sum(child["size"] for child in result["children"]), job["size"])
        self.assertEqual(len(opens), len(result["children"]))


if __name__ == "__main__":
    unittest.main()
