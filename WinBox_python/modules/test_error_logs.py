"""错误日志的持久化、保留、崩溃和导出回归。"""
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

from modules.error_logs import ErrorFileHandler, ErrorLogStore, record_message, redact_error
from modules.error_log_export import export_error_logs


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = ErrorLogStore(self.root / "logs", "test")

    def test_errors_only_and_persist_across_restart(self):
        handler = ErrorFileHandler(self.store)
        logger = logging.getLogger("winbox.unit")
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        with patch.object(logger, "level", logging.DEBUG):
            for level in ("info", "success", "warning"):
                record_message("ignored " + level, level, "unit")
            logger.warning("ignored warning")
            record_message("saved failure", "error", "unit")
        restarted = ErrorLogStore(self.store.directory)
        self.assertEqual(len(restarted.files()), 1)
        text = restarted.files()[0][0].read_text("utf-8")
        self.assertIn("saved failure", text)
        self.assertNotIn("ignored", text)
        export_error_logs(self.root / "export.zip", restarted)
        with zipfile.ZipFile(self.root / "export.zip") as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(len(json.loads(archive.read("manifest.json"))["included"]), 1)

    def test_exact_seven_day_cutoff_and_unknown_file_preserved(self):
        now = time.time()
        for age, name in ((7 * 86400 + 1, "old"), (7 * 86400 - 1, "recent")):
            path = self.store.new_path("error")
            path.write_text(name)
            os.utime(path, (now-age, now-age))
        unknown = self.store.directory / "user-notes.log"
        unknown.write_text("keep")
        os.utime(unknown, (0, 0))
        self.store.clock = lambda: now
        self.store.cleanup()
        self.assertEqual([p.read_text() for p, _ in self.store.files()], ["recent"])
        self.assertTrue(unknown.exists())

    def test_live_session_cleans_expired_logs_when_next_error_arrives(self):
        self.store.append("old")
        old = self.store.error_path
        os.utime(old, (0, 0))
        self.store.append("new")
        self.assertEqual(self.store.error_path.read_text().strip(), "new")

    def test_rotation_and_total_budget(self):
        with patch("modules.error_logs.MAX_FILE_BYTES", 180), patch("modules.error_logs.MAX_TOTAL_BYTES", 380):
            for _ in range(12):
                self.store.append("x" * 100)
        files = self.store.files()
        self.assertLessEqual(sum(i.st_size for _, i in files), 380)
        self.assertTrue(all(i.st_size <= 180 for _, i in files))

    def test_private_fields_not_written_or_exported(self):
        text = "ordinary failure\npassword=hello\ntoken=abc\nhttps://me:pw@example.org/a\nAA:BB:CC:DD:EE:FF\n-----BEGIN PRIVATE KEY-----\nprivate-body\n-----END PRIVATE KEY-----"
        self.store.append(text)
        export_error_logs(self.root / "safe.zip", self.store)
        with zipfile.ZipFile(self.root / "safe.zip") as archive:
            payload = "\n".join(archive.read(name).decode() for name in archive.namelist())
        for secret in ("hello", "token=abc", "me:pw", "AA:BB:CC:DD:EE:FF", "private-body"):
            self.assertNotIn(secret, payload)
        self.assertIn("ordinary failure", payload)

    def test_cancel_preserves_destination(self):
        self.store.append("failure")
        destination = self.root / "keep.zip"
        destination.write_bytes(b"original")
        event = threading.Event()
        event.set()
        with self.assertRaises(InterruptedError):
            export_error_logs(destination, self.store, cancel=event)
        self.assertEqual(destination.read_bytes(), b"original")
        self.assertFalse(list(self.root.glob("*.part")))

    def test_empty_export_does_not_create_archive(self):
        with self.assertRaises(ValueError):
            export_error_logs(self.root / "empty.zip", self.store)
        self.assertFalse((self.root / "empty.zip").exists())

    def test_export_truncates_oversized_native_stack(self):
        path = self.store.new_path("crash")
        path.write_bytes(b"stack\n" * (200000))
        export_error_logs(self.root / "large.zip", self.store)
        with zipfile.ZipFile(self.root / "large.zip") as archive:
            data = archive.read("errors/" + path.name)
        self.assertTrue(data.endswith(b"[truncated at 1 MiB]"))

    def test_write_failure_does_not_break_business_and_is_visible(self):
        handler = ErrorFileHandler(self.store)
        with patch.object(self.store, "append", side_effect=OSError("disk full")):
            handler.emit(logging.LogRecord("unit", logging.ERROR, __file__, 1, "error", (), None))
        self.assertEqual(self.store.last_error, "disk full")

    def test_directory_link_is_rejected(self):
        linked = self.root / "linked"
        try:
            linked.symlink_to(self.store.directory, target_is_directory=True)
        except OSError:
            self.skipTest("Symbolic link privilege unavailable")
        with self.assertRaises(OSError):
            ErrorLogStore(linked)


class ProcessTests(unittest.TestCase):
    def run_child(self, directory, action):
        script = (
            "import sys, threading, faulthandler\n"
            "from modules.error_log_hooks import install_error_logging\n"
            "hooks=install_error_logging('child',sys.argv[1])\n" + action)
        return subprocess.run([sys.executable, "-c", script, str(directory)],
            capture_output=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def test_unhandled_exception_survives_process_exit(self):
        with tempfile.TemporaryDirectory() as root:
            result = self.run_child(root, "raise RuntimeError('synthetic crash')\n")
            self.assertNotEqual(result.returncode, 0)
            logs = [path.read_text("utf-8") for path in Path(root).glob("error-*.log")]
            self.assertTrue(any("RuntimeError: synthetic crash" in text and "Traceback" in text for text in logs))

    def test_thread_exception_is_saved(self):
        with tempfile.TemporaryDirectory() as root:
            result = self.run_child(root,
                "def bad(): raise ValueError('thread failure')\n"
                "t=threading.Thread(target=bad); t.start(); t.join()\n")
            self.assertEqual(result.returncode, 0)
            self.assertTrue(any("thread failure" in p.read_text("utf-8") for p in Path(root).glob("error-*.log")))

    def test_pre_enabled_native_handler_uses_persistent_file(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"PYTHONFAULTHANDLER": "1"}):
            result = self.run_child(root, "assert hooks.crash_stream is not None\n")
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_clean_exit_has_no_error_files(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(self.run_child(root, "").returncode, 0)
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_native_crash_has_stack_after_restart(self):
        with tempfile.TemporaryDirectory() as root:
            result = self.run_child(root,
                "import ctypes, os\n"
                "if os.name=='nt': ctypes.windll.kernel32.SetErrorMode(0x8003)\n"
                "faulthandler._sigsegv()\n")
            self.assertNotEqual(result.returncode, 0)
            logs = list(Path(root).glob("crash-*.log"))
            self.assertTrue(logs)
            self.assertTrue(any(p.stat().st_size > 0 for p in logs))
            destination = Path(root) / "export.zip"
            store = ErrorLogStore(root)
            export_error_logs(destination.parent.parent / (Path(root).name + "-test.zip"), store)
            (destination.parent.parent / (Path(root).name + "-test.zip")).unlink()


if __name__ == "__main__":
    unittest.main()
