"""真实 Windows spawn 验证：档位、取消、错误、期限及无残留进程。"""

import multiprocessing
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from .wordlist_operations import WordlistRequest, WordlistCancelled
from .wordlist_process import ProcessCancellation, run_isolated


def _unresponsive_child(request, cancel, pipe):
    """模拟不响应取消的系统调用，只供强制回收测试。"""
    pipe.send(("progress", {"phase": "blocked"}))
    threading.Event().wait(30)


def _interrupted_probe(request, cancel, progress):
    """模拟来源预检使用标准 InterruptedError 响应停止。"""
    if not cancel.wait(2):
        raise TimeoutError("Test cancellation not delivered")
    raise InterruptedError("Probe cancelled")


def _orphan_coordinator(request, ready):
    """把自有 worker PID 交给测试后等待，模拟应用突然退出。"""
    def progress(_):
        ready.send(multiprocessing.active_children()[0].pid)
        threading.Event().wait(30)
    run_isolated(request, ProcessCancellation(), progress)


@unittest.skipUnless(os.name == "nt", "Windows scheduling policy")
class WordlistProcessTests(unittest.TestCase):
    """仅运行合成文件任务，不改变测试进程的资源优先级。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source.txt"
        self.source.write_bytes(b"a\nb\na\n")
        self.cancel = ProcessCancellation()

    def request(self, **kwargs):
        return WordlistRequest("merge", (str(self.source),), str(self.root / "out"), memory_mb=16, **kwargs)

    def tearDown(self):
        self.assertFalse([p for p in multiprocessing.active_children() if p.name == "WinBoxWordlist"])
        self.assertFalse([t for t in threading.enumerate() if t.name == "WinBoxWordlistSupervisor"])

    def test_actual_priority_classes_and_separate_pid(self):
        for mode, priority in (("low", 0x40), ("balanced", 0x4000), ("high", 0x20)):
            with self.subTest(mode=mode):
                result = run_isolated(self.request(performance=mode), ProcessCancellation(), lambda _: None)
                self.assertNotEqual(result["worker_pid"], os.getpid())
                self.assertEqual(result["priority_class"], priority)
                self.assertEqual(set(Path(result["files"][0]).read_bytes().splitlines()), {b"a", b"b"})

    def test_cancel_running_child_and_cleanup(self):
        self.source.write_bytes(b"a\nb\na\n" * 200000)
        def progress(payload):
            if payload.get("phase") == "哈希分区":
                self.cancel.set()
        started = time.monotonic()
        with self.assertRaises(WordlistCancelled):
            run_isolated(self.request(), self.cancel, progress)
        self.assertLess(time.monotonic() - started, 8)
        self.assertFalse(list((self.root / "out").glob(".wordlist-*")))

    def test_cancelled_preflight_is_not_reported_as_worker_failure(self):
        with self.assertRaises(WordlistCancelled):
            run_isolated(self.request(), self.cancel, lambda _: self.cancel.set(), _interrupted_probe)
        self.assertFalse((self.root / "out").exists())

    def test_timeout_error_and_callback_failure_reap_child(self):
        with self.assertRaises((TimeoutError, RuntimeError)):
            run_isolated(self.request(timeout_seconds=0.001), ProcessCancellation(), lambda _: None)
        self.source.unlink()
        result = run_isolated(self.request(), ProcessCancellation(), lambda _: None)
        self.assertEqual(result["files"], [])
        self.assertEqual(result["skipped_sources"][0]["path"], str(self.source))
        self.source.write_bytes(b"a\n" * 200000)
        def broken(_):
            raise LookupError("synthetic subscriber failure")
        with self.assertRaisesRegex(LookupError, "subscriber"):
            run_isolated(self.request(), ProcessCancellation(), broken)

    def test_compare_save_as_cancel_error_keep_sources_and_prior_output(self):
        """真实 spawn 比对只发布新结果，取消和错误均保留来源与前次产物。"""
        target = self.root / "target.txt"
        original = b"keep\r\na\nkeep\nlast\r"
        target.write_bytes(original)
        request = replace(self.request(), operation="compare", target=str(target))
        result = run_isolated(request, ProcessCancellation(), lambda _: None)
        output = Path(result["files"][0])
        expected = b"keep\r\nkeep\nlast\r"
        self.assertEqual(output.read_bytes(), expected)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(self.source.read_bytes(), b"a\nb\na\n")
        self.source.write_bytes(b"a\nb\na\n" * 400000)
        source_bytes = self.source.read_bytes()
        def cancel(payload):
            if payload["phase"] == "哈希分区":
                self.cancel.set()
        with self.assertRaises(WordlistCancelled):
            run_isolated(request, self.cancel, cancel)
        self.assertEqual(self.source.read_bytes(), source_bytes)
        self.assertEqual(target.read_bytes(), original)
        target.write_bytes(b"\xef\xbb\xbf\xff")
        with self.assertRaises(RuntimeError):
            run_isolated(request, ProcessCancellation(), lambda _: None)
        self.assertEqual(target.read_bytes(), b"\xef\xbb\xbf\xff")
        self.assertEqual(output.read_bytes(), expected)
        self.assertEqual(list((self.root / "out").iterdir()), [Path(result["output_dir"])])
        self.assertFalse(list(self.root.rglob("*.bak")))
        self.assertFalse(list(self.root.rglob(".wordlist-*")))

    def test_unresponsive_child_is_force_reaped(self):
        context = multiprocessing.get_context("spawn")
        original = context.Process
        def process(**kwargs):
            kwargs["target"] = _unresponsive_child
            return original(**kwargs)
        started = time.monotonic()
        with patch.object(context, "Process", side_effect=process), patch(
                "modules.crack_services.wordlist_process.multiprocessing.get_context", return_value=context):
            with self.assertRaisesRegex(RuntimeError, "5 秒"):
                run_isolated(self.request(), self.cancel, lambda _: self.cancel.set())
        self.assertLess(time.monotonic() - started, 12)

    def test_parent_crash_does_not_leave_worker(self):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        context = multiprocessing.get_context("spawn")
        reader, writer = context.Pipe(False)
        self.source.write_bytes(b"a\nb\n" * 1000000)
        parent = context.Process(target=_orphan_coordinator, args=(self.request(), writer))
        handle = None
        try:
            parent.start()
            writer.close()
            self.assertTrue(reader.poll(5), "coordinator did not report worker")
            pid = reader.recv()
            handle = kernel.OpenProcess(0x00100000, False, pid)
            self.assertTrue(handle)
            parent.terminate()
            parent.join(5)
            self.assertFalse(parent.is_alive())
            self.assertEqual(kernel.WaitForSingleObject(handle, 8000), 0, "orphan worker did not exit")
        finally:
            if parent.is_alive():
                parent.terminate()
                parent.join(5)
            parent.close()
            if handle:
                kernel.CloseHandle(handle)
            reader.close()
            writer.close()


if __name__ == "__main__":
    unittest.main()
