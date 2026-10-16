"""Offline resource and error-output regression tests."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from .openwrt.process_output import (
    MAX_ERROR_LOG_BYTES, error_sink_command, output_launch_command,
)


class OutputBoundaryTests(unittest.TestCase):
    def shell(self):
        path = Path("C:/Program Files/Git/bin/bash.exe")
        if not path.is_file():
            self.skipTest("Git Bash unavailable")
        return str(path)

    def test_large_error_stream_is_bounded_and_fully_drained(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "errors.log"
            # Git Bash accepts forward-slash Windows paths.
            body = b"startup error\n" + b"x" * (2 * 1024 * 1024)
            command = error_sink_command(target.as_posix())
            completed = subprocess.run(
                [self.shell(), "--noprofile", "--norc", "-c", command],
                input=body, capture_output=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertLessEqual(target.stat().st_size, MAX_ERROR_LOG_BYTES)
            self.assertTrue(target.read_bytes().startswith(b"startup error\n"))
            self.assertFalse(completed.stdout)

    def test_launch_syntax_and_real_worker_identity(self):
        command = output_launch_command(
            "hcxdumptool", "sh -c 'exec sleep 30'", "/tmp/owned/tool.log")
        self.assertIn("exec sh -c", command)
        self.assertIn(">/dev/null 2>", command)
        self.assertIn("mkfifo", command)
        self.assertNotIn("sleep 1", command)
        parsed = subprocess.run(
            [self.shell(), "--noprofile", "--norc", "-n"],
            input=command + "pid=$!; echo $pid", text=True,
            capture_output=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(parsed.returncode, 0, parsed.stderr)

    def test_other_tools_keep_original_output_contract(self):
        command = output_launch_command("reaver", "reaver fixture", "/tmp/owned/log")
        self.assertIn("2>&1 &", command)
        self.assertNotIn("mkfifo", command)

    def test_invalid_log_directory_is_rejected(self):
        for path in ("relative.log", "/log", "/tmp/../etc/log"):
            with self.assertRaises(ValueError):
                output_launch_command("airodump-ng", "fixture", path)


class ResourceBudgetTests(unittest.TestCase):
    shell = OutputBoundaryTests.shell
    def test_budget_distinguishes_low_space_and_large_workspace(self):
        from .openwrt.remote_resources import resource_check_command
        for free, used, expected in ((60000, 100, 0), (100, 100, 80),
                                     (60000, 40000, 81)):
            prelude = (
                "df() { printf 'header\\nfs 100000 0 " + str(free) + " 0 /tmp\\n'; }; "
                "du() { printf '" + str(used) + "\\t/tmp/owned\\n'; }; "
            )
            result = subprocess.run(
                [self.shell(), "--noprofile", "--norc", "-c",
                 prelude + resource_check_command("/tmp/owned") + "exit 0"],
                capture_output=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.assertEqual(result.returncode, expected, result.stderr)

    def test_quota_failure_is_a_batch_fatal_error(self):
        from .openwrt.remote_resources import CaptureResourceError, raise_resource_error
        for code in (80, 81):
            with self.assertRaises(CaptureResourceError):
                raise_resource_error(code)
        raise_resource_error(0)
        raise_resource_error(1)

    def test_cleanup_requires_known_finished_id_and_no_live_reference(self):
        from .openwrt.remote_resources import finished_cleanup_command
        command = finished_cleanup_command(["ours123", "../system", "bad;id"])
        self.assertIn("/tmp/winbox-capture/ours123", command)
        self.assertNotIn("system", command)
        self.assertNotIn("bad", command)
        self.assertIn('[ ! -L "$d" ]', command)
        self.assertIn('/proc/[0-9]*/cmdline', command)
        self.assertIn('[ "$busy" = 1 ] || rm', command)
        self.assertNotIn("mmin", command)
        self.assertEqual(finished_cleanup_command([]), "echo done")
        parsed = subprocess.run(
            [self.shell(), "--noprofile", "--norc", "-n"], input=command,
            text=True, capture_output=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(parsed.returncode, 0, parsed.stderr)

    def test_guard_applies_to_actual_poll_and_preserves_handle(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock
        from .openwrt.remote_process import RemoteProcessHandle, RemoteProcessManager
        from .openwrt.remote_resources import CaptureResourceError
        runner = Mock()
        runner.run.return_value = NS(exit_code=80, cancelled=False, timed_out=False)
        manager = RemoteProcessManager(runner)
        handle = RemoteProcessHandle(123, "456", "airodump-ng", "owned", "/tmp/owned")
        manager.register(handle)
        with self.assertRaises(CaptureResourceError):
            manager.is_running(handle)
        self.assertEqual(manager.handles(), (handle,))
        self.assertIn("du -sk", runner.run.call_args.args[1])

    def test_startup_contains_bounded_sink_and_quota_in_both_watchdogs(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock
        from .openwrt.remote_process import RemoteProcessManager
        for renewable in (False, True):
            runner = Mock()
            runner.run.return_value = NS(
                exit_code=0, timed_out=False, cancelled=False,
                stdout="123 456", stderr="")
            manager = RemoteProcessManager(runner)
            manager.supervise = Mock(return_value=False)
            manager.start("hcxdumptool", "sleep 30", "owned", "/tmp/owned",
                          max_runtime=600,
                          **({"renewable_output": "/tmp/owned/out"} if renewable else {}))
            command = runner.run.call_args.args[1]
            self.assertIn("WINBOX_WATCHDOG_TMP_LOW", command)
            self.assertIn("WINBOX_WATCHDOG_WORKSPACE_LIMIT", command)
            parsed = subprocess.run(
                [self.shell(), "--noprofile", "--norc", "-n"], input=command,
                text=True, capture_output=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.assertEqual(parsed.returncode, 0, parsed.stderr)


class ResourcePropagationTests(unittest.TestCase):
    def test_real_batch_stops_on_resource_error_even_after_cleanup_wrapping(self):
        from unittest.mock import Mock, patch
        from .test_handshake_batch_contract import BatchContractTests
        from .backends.openwrt_backend import OpenWrtCaptureBackend
        from .openwrt.models import CaptureCleanupError
        from .openwrt.remote_resources import CaptureResourceError
        for wrapped in (False, True):
            fixture = BatchContractTests()
            fixture.setUp()
            try:
                backend = fixture.backend
                backend._capture_single_handshake = (
                    OpenWrtCaptureBackend._capture_single_handshake.__get__(backend))
                backend._ensure_remote_tmp = Mock()
                backend._find_scan_radio = Mock(return_value="phy1")
                backend._maybe_takeover = Mock(return_value=None)
                backend.radio_session = Mock()
                backend._restore_task_wireless = Mock(return_value=[])
                backend.handshake_capture = Mock()
                error = CaptureResourceError("resource budget exhausted")
                backend.handshake_capture.capture_passive.side_effect = (
                    CaptureCleanupError("resource; stop failed", ("stop failed",),
                                        primary_error=error) if wrapped else error)
                with patch("modules.capture_services.capture_logging.save_ssh_failure",
                           return_value=""):
                    batch = fixture.run_batch()
                self.assertEqual(batch.status, "resource_limit")
                self.assertEqual(batch.planned_total, 2)
                backend.handshake_capture.capture_passive.assert_called_once()
                self.assertEqual(batch.cleanup_errors, ("stop failed",) if wrapped else ())
            finally:
                fixture.doCleanups()

    def test_low_space_prevents_wireless_creation(self):
        from unittest.mock import Mock, patch
        from .test_handshake_batch_contract import BatchContractTests
        from .backends.openwrt_backend import OpenWrtCaptureBackend
        from .openwrt.remote_resources import CaptureResourceError
        fixture = BatchContractTests()
        fixture.setUp()
        try:
            backend = fixture.backend
            backend._capture_single_handshake = (
                OpenWrtCaptureBackend._capture_single_handshake.__get__(backend))
            # Batch admission passes, but the first group's fresh check fails.
            backend._ensure_remote_tmp = Mock(
                side_effect=[None, CaptureResourceError("low tmp")])
            backend._find_scan_radio = Mock()
            backend._restore_task_wireless = Mock(return_value=[])
            with patch("modules.capture_services.capture_logging.save_ssh_failure",
                       return_value=""):
                batch = fixture.run_batch()
            self.assertEqual(batch.status, "resource_limit")
            backend._find_scan_radio.assert_not_called()
            self.assertEqual(backend._ensure_remote_tmp.call_count, 2)
        finally:
            fixture.doCleanups()

    def test_resource_error_from_renew_is_not_swallowed_by_diagnostics(self):
        """资源类错误（/tmp 不足等）必须原样透出，不能被日志/诊断逻辑改写。"""
        from types import SimpleNamespace as NS
        from unittest.mock import Mock
        from .openwrt.remote_process import RemoteProcessHandle
        from .openwrt.remote_resources import CaptureResourceError
        from .openwrt.remote_process import RemoteProcessManager
        runner = Mock()
        runner.ssh_client._client = object()
        runner.run.side_effect = CaptureResourceError("low tmp")
        manager = RemoteProcessManager(runner)
        handle = RemoteProcessHandle(123, "456", "hcxdumptool", "owned", "/tmp/owned")
        manager._leases["owned"] = (handle, "/tmp/owned/.winbox-lease-x", runner.ssh_client._client)
        manager._handles["owned"] = handle
        with self.assertRaises(CaptureResourceError):
            manager.renew_watchdog(handle)


class FullOutputLaunchTests(unittest.TestCase):
    shell = OutputBoundaryTests.shell
    def test_actual_fifo_launch_keeps_pid_bounds_errors_and_preserves_data(self):
        import shlex
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def posix(path):
                return "/" + path.drive[0].lower() + path.as_posix()[2:]
            log, data, identity = (root / n for n in ("errors.log", "capture.bin", "pid"))
            body = (
                "printf '%s' \"$$\" >" + shlex.quote(posix(identity)) + "; "
                "printf screen; "
                "dd if=/dev/zero of=" + shlex.quote(posix(data)) + " bs=1024 count=100 2>/dev/null; "
                "printf 'startup error\\n' >&2; "
                "dd if=/dev/zero bs=1024 count=2048 >&2 2>/dev/null"
            )
            command = output_launch_command(
                "hcxdumptool", "sh -c " + shlex.quote(body), posix(log))
            command += 'pid=$!; wait "$pid"; worker_status=$?; wait; printf "%s %s" "$pid" "$worker_status"'
            result = subprocess.run(
                [self.shell(), "--noprofile", "--norc", "-c", command],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            pid, status = result.stdout.split()
            self.assertEqual(identity.read_text(), pid)
            self.assertEqual(status, "0")
            self.assertLessEqual(log.stat().st_size, MAX_ERROR_LOG_BYTES)
            self.assertTrue(log.read_bytes().startswith(b"startup error\n"))
            self.assertEqual(data.stat().st_size, 100 * 1024)
            self.assertEqual(sorted(p.name for p in root.iterdir()),
                             ["capture.bin", "errors.log", "pid"])
