"""Bounded fake-console tests of checkpoint exit and in-process pause."""

import queue
import unittest
from collections import deque
from pathlib import Path

from .hashcat_runner import HashcatPlan, HashcatRunner


class ConsoleFixture:
    def __init__(self, status, *, checkpoint=True):
        self.output = queue.Queue()
        self.output.put(status)
        self.stdout = self.stdin = self
        self.returncode = None
        self.keys = []
        self.checkpoint = checkpoint
        self.closed = False

    def read1(self, size):
        return self.output.get(timeout=2)

    def write(self, raw):
        key = raw.decode("ascii").strip()
        self.keys.append(key)
        if key == "p":
            self.output.put(b"Status: Paused\n")
        elif key == "r":
            self.output.put(b"Status: Running\nProgress: 70/100\n")
        elif key == "c" and self.checkpoint:
            self.finish(3)
        elif key == "q":
            self.finish(2)

    def flush(self):
        pass

    def finish(self, code=1):
        self.returncode = code
        self.output.put(b"")

    def poll(self):
        return self.returncode

    def kill(self):
        self.finish(-9)

    def wait(self, timeout):
        return self.returncode

    def close(self):
        self.closed = True


class CheckpointStopTests(unittest.TestCase):
    def test_pause_target_finished_before_and_after_pipe_cleanup(self):
        runner = HashcatRunner(HashcatPlan(session_dir=Path(".")))
        process = ConsoleFixture(b"")
        runner._process = process
        self.assertFalse(runner.pause_target_finished())
        process.finish()
        self.assertTrue(runner.pause_target_finished())
        runner.close()
        self.assertIsNone(runner._process)
        self.assertTrue(runner.pause_target_finished())

    def run_protocol(self, initial, callback, *, checkpoint=True):
        process = ConsoleFixture(initial, checkpoint=checkpoint)
        messages = []
        runner = HashcatRunner(HashcatPlan(session_dir=Path(".")),
                               lambda payload: callback(runner, process, payload),
                               lambda text, level: messages.append((text, level)))
        runner._process = process
        runner._job_phase = "test"
        runner._job_index = runner._job_total = 1
        runner._recent_lines = deque(maxlen=200)
        runner.CHECKPOINT_TIMEOUT = 0.3
        runner.EXIT_TIMEOUT = 0.3
        try:
            runner._drain("synthetic")
        finally:
            runner._cleanup_process()
        return process, messages

    def test_running_cancel_uses_checkpoint_not_immediate_quit(self):
        process, _ = self.run_protocol(b"Status: Running\nProgress: 10/100\n",
            lambda runner, process, payload: runner.request_stop() if payload.get("current") == 10 else None)
        self.assertEqual(process.keys, ["c"])
        self.assertEqual(process.returncode, 3)

    def test_paused_cancel_resumes_then_checkpoints(self):
        process, _ = self.run_protocol(b"Status: Paused\n",
            lambda runner, process, payload: runner.request_stop() if payload.get("paused") else None)
        self.assertEqual(process.keys, ["r", "c"])
        self.assertEqual(process.returncode, 3)

    def test_pause_resume_keeps_same_process_and_progress(self):
        seen = []
        def callback(runner, process, payload):
            if payload.get("current") == 10:
                seen.append(10)
                runner.request_pause(True)
            elif payload.get("paused") is True:
                runner.request_pause(False)
            elif payload.get("current") == 70:
                seen.append(70)
                process.finish()
        process, _ = self.run_protocol(b"Status: Running\nProgress: 10/100\n", callback)
        self.assertEqual(process.keys, ["p", "r"])
        self.assertEqual(seen, [10, 70])

    def test_checkpoint_timeout_is_bounded_and_warns_of_recomputation(self):
        process, messages = self.run_protocol(b"Status: Running\nProgress: 10/100\n",
            lambda runner, process, payload: runner.request_stop() if payload.get("current") == 10 else None,
            checkpoint=False)
        self.assertEqual(process.keys, ["c", "q"])
        self.assertTrue(any(level == "warning" for _, level in messages))
