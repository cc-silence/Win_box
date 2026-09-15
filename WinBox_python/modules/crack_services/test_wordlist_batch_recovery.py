"""批处理性能契约与真实异常进程恢复，输入和数据库全部为临时合成数据。"""

from contextlib import closing
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from . import wordlist_resume as resume
from .wordlist_operations import WordlistRequest, run_wordlist_operation
from .wordlist_resume_store import EntryBatch, output_rows
from .wordlist_summary import skipped_summary


def _interrupted_writer(request, sender):
    """先提交一批，再真实写入两批未提交数据，等待父测试模拟进程崩溃。"""
    connect = sqlite3.connect
    original = resume.raw_records
    class SpillConnection(sqlite3.Connection):
        def execute(self, statement, *args, **kwargs):
            if statement.startswith("PRAGMA cache_size="):
                statement = "PRAGMA cache_size=-64"
            return super().execute(statement, *args, **kwargs)

    def open_database(*args, **kwargs):
        return connect(*args, **dict(kwargs, factory=SpillConnection))

    def records(*args):
        with closing(original(*args)) as rows:
            for index, row in enumerate(rows):
                if index == 8192:
                    resume._CHECKPOINT_SECONDS = 900
                if index == 24576:
                    sender.send("uncommitted-ready")
                    os._exit(77)
                yield row
    try:
        with patch.object(resume, "_CHECKPOINT_SECONDS", 0), patch.object(resume, "raw_records", records), \
                patch.object(resume.sqlite3, "connect", open_database):
            run_wordlist_operation(request, None, None)
    except Exception as exc:
        sender.send(("error", repr(exc)))
    finally:
        sender.close()


class BatchRecoveryTests(unittest.TestCase):
    def test_killed_writer_rolls_back_uncommitted_data_and_resumes_exactly(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                source = root / "source.txt"
                raw = b"".join(f"candidate{i:08d}\n".encode() for i in range(40000))
                source.write_bytes(raw)
                out = root / "out"
                stage = out / (".wordlist-resume-" + "a" * 32)
                request = WordlistRequest("auto", (str(source),), str(out), memory_mb=128,
                                          resume_dir=str(stage), timeout_seconds=90)
                ctx = multiprocessing.get_context("spawn")
                receiver, sender = ctx.Pipe(duplex=False)
                process = ctx.Process(target=_interrupted_writer, args=(request, sender))
                try:
                    process.start()
                    sender.close()
                    self.assertTrue(receiver.poll(20), "writer did not reach uncommitted stage")
                    self.assertEqual(receiver.recv(), "uncommitted-ready")
                    process.join(5)
                    self.assertFalse(process.is_alive())
                    self.assertEqual(process.exitcode, 77)
                    journal = stage / "progress.sqlite-journal"
                    self.assertGreater(journal.stat().st_size, 512)
                    with journal.open("rb") as stream:
                        self.assertNotEqual(stream.read(8), b"\0" * 8)
                    if legacy:
                        (stage / "progress.json").unlink()
                    with patch.object(resume.sqlite3, "connect", side_effect=AssertionError("UI must not recover SQLite")):
                        view = resume.inspect_checkpoint(request)
                    expected_offset = len(b"candidate00000000\n") * 8192
                    if legacy:
                        self.assertTrue(view["pending_recovery"])
                    else:
                        self.assertEqual(view["current"], expected_offset)
                    offsets = []
                    original = resume.raw_records
                    def records(item, control, offset=0):
                        offsets.append(offset)
                        yield from original(item, control, offset)
                    with patch.object(resume, "raw_records", records):
                        result = run_wordlist_operation(request, None, None)
                    self.assertEqual(offsets, [expected_offset])
                    self.assertEqual((result["input_lines"], result["output_lines"], result["duplicate_lines"]), (40000, 40000, 0))
                    self.assertEqual(set(Path(result["files"][0]).read_bytes().splitlines()), set(raw.splitlines()))
                    self.assertEqual(source.read_bytes(), raw)
                finally:
                    if process.pid is not None:
                        if process.is_alive():
                            process.terminate()
                            process.join(5)
                        process.close()
                    receiver.close()
                    sender.close()

    def test_batch_bounds_duplicates_and_index_output_without_global_sort(self):
        batch = EntryBatch(16)
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE entries(id INTEGER PRIMARY KEY,value BLOB UNIQUE,tag INTEGER)")
            db.execute("CREATE INDEX entry_sources ON entries(tag)")
            for _ in range(10000):
                batch.add(b"same")
            self.assertEqual(len(batch.keys), 1)
            self.assertEqual(batch.flush(db, 0), 1)
            batch.add(b"same")
            self.assertEqual(batch.flush(db, 0), 0)
            db.execute("DELETE FROM entries")
            values = (b"\xef\xbb\xbfone", b"normal", b"\xef\xbb\xbftwo", b"end")
            db.executemany("INSERT INTO entries(value,tag) VALUES (?,0)", ((value,) for value in values))
            queries = []
            db.set_trace_callback(queries.append)
            result = list(output_rows(db, 0))
            db.set_trace_callback(None)
            self.assertEqual(result[0], b"normal")
            self.assertEqual(set(result), set(values))
            for query in queries:
                plan = db.execute("EXPLAIN QUERY PLAN " + query).fetchall()
                self.assertFalse(any("TEMP B-TREE" in row[-1] for row in plan), plan)
        for i in range(10000):
            batch.add(str(i).encode())
            if batch.full:
                break
        self.assertLessEqual(len(batch.keys), batch.MAX_RECORDS)
        self.assertLessEqual(batch.bytes, batch.limit + 300)

    def test_summary_separates_duplicate_files_missing_files_and_bad_lines(self):
        self.assertEqual(resume._CHECKPOINT_SECONDS, 900)
        text = skipped_summary(dict(duplicate_files=12, skipped_sources=[{}] * 2, skipped_lines=37))
        self.assertIn("重复字典 12 个", text)
        self.assertIn("不可用字典 2 个", text)
        self.assertIn("37 行", text)
        self.assertIn("未记录", skipped_summary({}))

    def test_bad_display_summary_does_not_discard_valid_database(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.txt"
            source.write_bytes(b"valid-password\n")
            out = root / "out"
            stage = out / (".wordlist-resume-" + "b" * 32)
            request = WordlistRequest("auto", (str(source),), str(out), resume_dir=str(stage))
            result = run_wordlist_operation(request, None, None)
            for text in ("{", json.dumps(dict(owner=stage.name, source="wrong", offset=0))):
                (stage / "progress.json").write_text(text, encoding="utf-8")
                with patch.object(resume.sqlite3, "connect", side_effect=AssertionError("no UI database access")):
                    self.assertTrue(resume.inspect_checkpoint(request)["pending_recovery"])
                self.assertTrue((stage / "progress.sqlite").is_file())
            self.assertEqual(run_wordlist_operation(request, None, None), result)


if __name__ == "__main__":
    unittest.main()
