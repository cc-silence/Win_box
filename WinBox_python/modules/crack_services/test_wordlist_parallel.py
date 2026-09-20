"""真实 spawn 分区、跨库提交失败及旧进度兼容；仅使用合成字典。"""

from contextlib import closing
from dataclasses import replace
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch
import uuid

from . import wordlist_entry_store as stores
from . import wordlist_resume as resume
from .wordlist_operations import WordlistRequest, WordlistCancelled, run_wordlist_operation as run_public_operation
from .wordlist_parallel_store import ParallelEntries
from .wordlist_resume_store import EntryBatch
from .wordlist_process import ProcessCancellation, run_isolated


def run_wordlist_operation(request, cancel, progress):
    """显式建立旧数据库夹具；后续恢复仍通过公共格式路由验收。"""
    if request.resume_dir and not Path(request.resume_dir).exists():
        return resume._run_resumable(request, cancel, progress)
    return run_public_operation(request, cancel, progress)


def _crashing_pool(stage, sender):
    """真实退出协调进程，检查子进程自行退出和未确认世代恢复。"""
    state = {"entry_storage": {"kind": "crc32-v1", "shards": 4}, "entry_epoch": 0}
    store = ParallelEntries(stage, state, 2, 16384, "balanced", True)
    batch = EntryBatch(128)
    batch.add(b"committed")
    store.flush(batch, 0)
    store.prepare(state)
    store.accept(state)
    saved = json.loads(json.dumps(state))
    batch.add(b"uncommitted")
    store.flush(batch, 1)
    store.prepare(state)
    sender.send((store.pids, saved))
    os._exit(77)


def _parallel_operation(request, cancel, progress):
    with patch.object(stores, "resource_plan", return_value=(2, 32768)):
        return run_wordlist_operation(request, cancel, progress)


class ParallelWordlistTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def request(self, inputs, **kwargs):
        output = self.root / uuid.uuid4().hex
        return WordlistRequest("auto", tuple(map(str, inputs)), str(output),
            resume_dir=str(output / (".wordlist-resume-" + uuid.uuid4().hex)), **kwargs)

    def source(self, name, content):
        path = self.root / name
        path.write_bytes(content)
        return path

    def result_keys(self, result):
        return [set(Path(path).read_bytes().splitlines()) for path in result["files"]]

    def test_parallel_matches_serial_ownership_hash_checks_and_bad_line_suffix(self):
        first = self.source("first.txt", b"common-key\nfirst-only\n\xff\nafter-error\n")
        copy = self.source("copy.txt", first.read_bytes())
        second = self.source("second.txt", b"common-key\nsecond-only\n")
        for prefer in (False, True):
            serial = run_wordlist_operation(self.request([first, copy, second],
                dedup_prefer_large=prefer, filter_length=True), None, None)
            with patch.object(stores, "resource_plan", return_value=(2, 32768)):
                result = run_wordlist_operation(self.request([first, copy, second],
                    dedup_prefer_large=prefer, filter_length=True), None, None)
            self.assertEqual(result["dedup_workers"], 2)
            self.assertEqual(len(set(result["dedup_worker_pids"])), 2)
            self.assertNotIn(os.getpid(), result["dedup_worker_pids"])
            self.assertEqual(self.result_keys(result), self.result_keys(serial))
            for key in ("input_lines", "output_lines", "duplicate_lines", "duplicate_files", "skipped_lines"):
                self.assertEqual(result[key], serial[key], key)
            self.assertIn(b"after-error", set.union(*self.result_keys(result)))
            self.assertFalse(set(result["dedup_worker_pids"]) & {p.pid for p in multiprocessing.active_children()})

    def test_pause_resume_changes_workers_and_keeps_full_source_offset(self):
        source = self.source("source.txt", b"".join(f"candidate{i:08d}\n".encode() for i in range(22000)))
        request = self.request([source])
        event = Event()
        original = resume.raw_records
        def records(*args):
            with closing(original(*args)) as rows:
                for number, row in enumerate(rows):
                    if number == 18000:
                        event.set()
                    yield row
        with patch.object(stores, "resource_plan", return_value=(2, 32768)), \
                patch.object(resume, "raw_records", records), self.assertRaises(WordlistCancelled):
            run_wordlist_operation(request, event, None)
        self.assertEqual(resume.inspect_checkpoint(request)["current"], 18000 * 18)
        offsets = []
        def resumed(item, control, offset):
            offsets.append(offset)
            yield from original(item, control, offset)
        with patch.object(stores, "resource_plan", return_value=(3, 32768)), patch.object(resume, "raw_records", resumed):
            result = run_wordlist_operation(replace(request, performance="high", memory_mb=768), None, None)
        self.assertEqual(offsets, [18000 * 18])
        self.assertEqual(result["dedup_workers"], 3)
        self.assertEqual(result["output_lines"], 22000)
        self.assertEqual(self.result_keys(result)[0], set(source.read_bytes().splitlines()))

    def test_prepared_shards_rollback_when_master_commit_fails(self):
        source = self.source("source.txt", b"".join(f"candidate{i:08d}\n".encode() for i in range(40000)))
        request = self.request([source])
        original = ParallelEntries.prepare
        calls = 0
        def prepare(store, state):
            nonlocal calls
            original(store, state)
            calls += 1
            if calls == 3:
                raise OSError("simulated master commit failure")
        with patch.object(stores, "resource_plan", return_value=(2, 32768)), \
                patch.object(resume, "_CHECKPOINT_SECONDS", 0), \
                patch.object(ParallelEntries, "prepare", prepare), self.assertRaisesRegex(OSError, "simulated"):
            run_wordlist_operation(request, None, None)
        stage = Path(request.resume_dir)
        with closing(sqlite3.connect(stage / "progress.sqlite")) as db:
            state = json.loads(db.execute("SELECT value FROM state").fetchone()[0])
        self.assertEqual(state["offset"], 16384 * 18)
        with patch.object(stores, "resource_plan", return_value=(2, 32768)):
            result = run_wordlist_operation(request, None, None)
        self.assertEqual(result["output_lines"], 40000)
        self.assertEqual(result["duplicate_lines"], 0)
        self.assertEqual(self.result_keys(result)[0], set(source.read_bytes().splitlines()))

    def test_hash_partition_collision_keeps_distinct_bytes(self):
        state = {"entry_storage": {"kind": "crc32-v1", "shards": 4}, "entry_epoch": 0}
        stage = self.root / "stage"
        stage.mkdir()
        with closing(ParallelEntries(stage, state, 2, 16384, "balanced", True)) as store:
            batch = EntryBatch(128, 2)
            for value in (b"one", b"two", b"one", b"three"):
                batch.add(value)
            with patch("modules.crack_services.wordlist_parallel_store.zlib.crc32", return_value=0):
                self.assertEqual(store.flush(batch, 0), 3)
            store.prepare(state)
            store.accept(state)
            self.assertEqual(set(store.rows(None)), {b"one", b"two", b"three"})

    def test_only_some_shards_prepared_roll_back_to_same_checkpoint(self):
        state = {"entry_storage": {"kind": "crc32-v1", "shards": 4}, "entry_epoch": 0}
        stage = self.root / "stage"
        stage.mkdir()
        with closing(ParallelEntries(stage, state, 2, 16384, "balanced", True)) as store:
            batch = EntryBatch(128)
            batch.add(b"committed")
            store.flush(batch, 0)
            store.prepare(state)
            store.accept(state)
            for index in range(100):
                batch.add(f"future-{index}".encode())
            store.flush(batch, 1)
            store.children[0][1].send(("prepare", state["entry_epoch"] + 1))
            store._receive([0])
        with closing(ParallelEntries(stage, state, 2, 16384, "balanced")) as store:
            self.assertEqual(set(store.rows(None)), {b"committed"})

    def test_deferred_source_removal_is_recoverable_before_and_after_master(self):
        stage = self.root / "stage"
        stage.mkdir()
        state = {"entry_storage": {"kind": "crc32-v1", "shards": 4}, "entry_epoch": 0}
        with closing(ParallelEntries(stage, state, 2, 16384, "balanced", True)) as store:
            batch = EntryBatch(128)
            batch.add(b"keep-until-master-commit")
            store.flush(batch, 0)
            store.prepare(state)
            store.accept(state)
            saved = json.loads(json.dumps(state))
            store.remove_source(0)
            store.prepare(state)
        with closing(ParallelEntries(stage, saved, 2, 16384, "balanced")) as store:
            self.assertEqual(set(store.rows(None)), {b"keep-until-master-commit"})
        with closing(ParallelEntries(stage, saved, 2, 16384, "balanced")) as store:
            store.remove_source(0)
            store.prepare(saved)  # 模拟总进度成功，但来不及给分区发送确认。
        with closing(ParallelEntries(stage, saved, 2, 16384, "balanced")) as store:
            self.assertEqual(set(store.rows(None)), set())

    def test_missing_shard_is_reported_without_opening_database_in_ui(self):
        source = self.source("source.txt", b"valid-password\n")
        request = self.request([source])
        with patch.object(stores, "resource_plan", return_value=(2, 16384)):
            run_wordlist_operation(request, None, None)
        (Path(request.resume_dir) / "entries-00.sqlite").unlink()
        with patch.object(resume.sqlite3, "connect", side_effect=AssertionError("UI database access")), \
                self.assertRaisesRegex(ValueError, "entries-00"):
            resume.inspect_checkpoint(request)

    def test_legacy_checkpoint_keeps_serial_storage(self):
        source = self.source("source.txt", b"valid-password\n")
        request = self.request([source])
        event = Event()
        original = resume.raw_records
        def records(*args):
            event.set()
            yield from original(*args)
        with patch.object(resume, "raw_records", records), self.assertRaises(WordlistCancelled):
            run_wordlist_operation(request, event, None)
        with patch.object(stores, "resource_plan", return_value=(4, 32768)):
            result = run_wordlist_operation(request, None, None)
        self.assertEqual(result["dedup_workers"], 1)
        self.assertEqual(result["output_lines"], 1)

    def test_actual_parent_crash_reaps_workers_and_rolls_back_future_epoch(self):
        import psutil
        stage = self.root / "stage"
        stage.mkdir()
        context = multiprocessing.get_context("spawn")
        receiver, sender = context.Pipe(False)
        process = context.Process(target=_crashing_pool, args=(stage, sender))
        try:
            process.start()
            sender.close()
            self.assertTrue(receiver.poll(15))
            pids, state = receiver.recv()
            process.join(5)
            self.assertEqual(process.exitcode, 77)
            for pid in pids:
                try:
                    psutil.Process(pid).wait(10)
                except psutil.NoSuchProcess:
                    pass
            with closing(ParallelEntries(stage, state, 2, 16384, "balanced")) as store:
                self.assertEqual(set(store.rows(None)), {b"committed"})
        finally:
            if process.is_alive():
                process.terminate()
                process.join(5)
            process.close()
            receiver.close()
            sender.close()

    def test_real_isolated_entry_cancels_resumes_and_discards_own_checkpoint(self):
        source = self.source("source.txt", b"".join(f"candidate{i:08d}\n".encode() for i in range(300000)))
        request = self.request([source])
        event = ProcessCancellation()
        def cancel(value):
            if value.get("phase") == "去重中":
                event.set()
        with self.assertRaises(WordlistCancelled):
            run_isolated(request, event, cancel, _parallel_operation)
        result = run_isolated(request, ProcessCancellation(), lambda _: None, _parallel_operation)
        self.assertEqual(result["dedup_workers"], 2)
        self.assertEqual(result["output_lines"], 300000)
        self.assertNotIn(result["worker_pid"], result["dedup_worker_pids"])
        resume.discard_checkpoint(request)
        self.assertFalse(Path(request.resume_dir).exists())
        self.assertEqual(self.result_keys(result)[0], set(source.read_bytes().splitlines()))

    def test_missing_source_after_pipeline_batch_retries_identical_copy(self):
        from .wordlist_operations import WordlistSourceMissing
        first = self.source("first.txt", b"".join(f"candidate{i:08d}\n".encode() for i in range(22000)))
        second = self.source("second.txt", first.read_bytes())
        original = resume.raw_records
        def records(item, *args):
            with closing(original(item, *args)) as reader:
                for number, row in enumerate(reader):
                    if item[0] == first and number == 18000:
                        raise WordlistSourceMissing(2, "synthetic missing source", str(first))
                    yield row
        with patch.object(stores, "resource_plan", return_value=(2, 32768)), patch.object(resume, "raw_records", records):
            result = run_wordlist_operation(self.request([first, second]), None, None)
        self.assertEqual(result["output_lines"], 22000)
        self.assertEqual(result["input_lines"], 22000)
        self.assertEqual(result["skipped_sources"][0]["path"], str(first))
        self.assertEqual(self.result_keys(result), [set(second.read_bytes().splitlines())])

    def test_resource_plan_honors_total_budget_and_small_task_fallback(self):
        request = self.request([], performance="high")
        with patch.object(stores.os, "cpu_count", return_value=64):
            self.assertEqual(stores.resource_plan(request, 1024)[0], 1)
            self.assertEqual(stores.resource_plan(replace(request, memory_mb=128), 2**30)[0], 1)
            workers, cache = stores.resource_plan(request, 2**30)
        self.assertLessEqual(workers, 5)
        self.assertLessEqual(cache // 1024 + workers * 40 + 96, 512)


def benchmark():
    """固定合成输入和预算对照；输出实际耗时，不把进程数量当作性能结论。"""
    import hashlib
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source = root / "synthetic.txt"
        with source.open("wb") as stream:
            for index in range(600000):
                stream.write(hashlib.sha256(str(index % 480000).encode()).hexdigest()[:32].encode() + b"\n")
        print(json.dumps(dict(pid=os.getpid(), cores=os.cpu_count(), input_bytes=source.stat().st_size)), flush=True)
        for workers in (1, 4):
            output = root / f"out-{workers}"
            request = WordlistRequest("auto", (str(source),), str(output), memory_mb=512,
                performance="high", timeout_seconds=150,
                resume_dir=str(output / (".wordlist-resume-" + uuid.uuid4().hex)))
            started = time.perf_counter()
            with patch.object(stores, "resource_plan", return_value=(workers, 196608)):
                result = run_wordlist_operation(request, None, None)
            assert result["output_lines"] == 480000, result
            print(json.dumps(dict(workers=workers, wall_seconds=round(time.perf_counter()-started, 3),
                worker_cpu_seconds=round(result["dedup_cpu_seconds"], 3),
                worker_pids=result["dedup_worker_pids"], output_lines=result["output_lines"])), flush=True)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    import sys
    benchmark() if "--benchmark" in sys.argv else unittest.main()
