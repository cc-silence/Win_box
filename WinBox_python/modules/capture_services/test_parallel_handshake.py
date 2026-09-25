"""真实线程及资源事务的离线并行验收，仅替换远端边界与数据来源。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event, Lock, enumerate as threads
from types import SimpleNamespace
from unittest.mock import Mock, patch
import shlex
import tempfile
import time
import unittest

from modules.capture_services.parallel_handshake import (
    RadioCapability, ParallelProgress, _RadioBackend, _DeadlineEvent,
    assign_targets, capture_parallel, discover_idle_radios,
)
from modules.capture_services.openwrt.command_runner import RemoteCommandResult
from modules.capture_services.openwrt.handshake_capture import HandshakeCaptureResult, HandshakeCaptureUpdate
from modules.capture_services.openwrt.remote_process import RemoteProcessHandle
from modules.capture_services.openwrt.ssh_client import OpenWrtSshClient
from modules.capture_services.test_auto_handshake import point

MODULE = "modules.capture_services.parallel_handshake"
BACKEND = "modules.capture_services.backends.openwrt_backend"
RADIO = "modules.capture_services.openwrt.radio_session"
CAPTURE = "modules.capture_services.openwrt.handshake_capture.OpenWrtHandshakeCapture"


class ParallelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.event = Event()
        self.radios = (RadioCapability("phy0", frozenset({("2.4G", 6)})),
                       RadioCapability("phy1", frozenset({("2.4G", 6), ("5G", 36)})))
        self.backend = SimpleNamespace(ssh_client=SimpleNamespace(connected=True), command_runner=Mock())
        self.settings = {"resolved_output_dir": self.tmp.name, "idle_timeout_seconds": 5,
                         "active_deauth": True, "allow_radio_takeover": True}
        self.owned = {}
        self.lock = Lock()
        self.calls, self.stops, self.workspaces = [], [], []
        self.barrier = None
        self.fail = ""
        self.cleanup_fail = False
        self.cancel_capture = False
        self.wait_for_saved = None
        self.updates = []
        for target, kwargs in (
            (MODULE + ".discover_idle_radios", {"return_value": (self.radios, ())}),
            ("modules.capture_services.openwrt.command_runner.OpenWrtCommandRunner.run",
             {"autospec": True, "side_effect": self.command}),
            (RADIO + ".probe_monitor_capability", {"return_value": (True, "")}),
            (RADIO + ".read_monitor_status", {"return_value": "ready"}),
            (CAPTURE + ".capture_passive", {"autospec": True, "side_effect": self.capture}),
            (BACKEND + ".local_session_root", {"return_value": Path(self.tmp.name) / "work"}),
            (BACKEND + "._convert_handshake_products", {"return_value": ("", "", "", "")}),
        ):
            p = patch(target, **kwargs)
            p.start()
            self.addCleanup(p.stop)

    def command(self, runner, name, command, timeout, cancel_event=None):
        self.assertGreater(timeout, 0)
        with self.lock:
            if name == "check_idle_radio":
                phy = command.split(";", 1)[0].split("=", 1)[1].strip("'")
                return RemoteCommandResult(name, 0, "busy" if phy in self.owned else "idle")
            parts = shlex.split(command)
            if name == "create_monitor":
                phy, interface = parts[2], parts[5]
                self.assertNotIn(phy, self.owned)
                self.owned[phy] = interface
            elif name == "remove_monitor":
                interface = parts[2]
                phy = next(key for key, value in self.owned.items() if value == interface)
                del self.owned[phy]
            elif name.startswith("stop_"):
                self.stops.append(command)
            elif name == "cleanup_capture_workspace" and self.cleanup_fail:
                return RemoteCommandResult(name, -1, timed_out=True)
        return RemoteCommandResult(name, 0)

    def capture(self, executor, workspace, interface, session, target, seconds, manager,
                event, progress, active, tag, heal):
        self.assertFalse(active)
        self.assertEqual(seconds, 5)
        with self.lock:
            phy = next(key for key, value in self.owned.items() if value == interface)
            self.calls.append((phy, target.bssid, interface, session))
            self.workspaces.append(workspace)
        handle = RemoteProcessHandle(100 + int(phy[-1]), "1234", "fixture", session, str(workspace.remote_dir))
        executor.process_manager.register(handle)
        try:
            progress(HandshakeCaptureUpdate(1, 5))
            if self.barrier:
                self.barrier.wait(3)
            if self.cancel_capture:
                self.event.set()
                self.assertTrue(event.is_set())
                raise RuntimeError("cancelled fixture")
            if self.wait_for_saved is not None and phy == "phy1":
                self.assertTrue(self.wait_for_saved.wait(3))
                self.event.set()
                raise RuntimeError("cancel after other lane saved")
            if phy == self.fail:
                raise RuntimeError("one lane failed")
            path = workspace.local_dir / "fixture.cap"
            path.write_bytes(target.bssid.encode("ascii"))
            return HandshakeCaptureResult(str(path), target.bssid, target.ssid, "m1m2")
        finally:
            executor.process_manager.stop(handle)
            self.assertFalse(executor.process_manager.handles())

    def run_capture(self, targets=None):
        result = capture_parallel(self.backend, self.settings, targets or (point(), point(2)),
                                  self.event, self.updates.append, Mock())
        self.assertFalse(self.owned)
        self.assertFalse(any(t.name.startswith("WinBoxRadio") for t in threads()))
        return result

    def test_two_radios_really_overlap_and_isolate_resources_and_same_ssid_outputs(self):
        self.barrier = Barrier(2)
        result = self.run_capture()
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(result.results), 2)
        for index in range(4):
            self.assertEqual(len({call[index] for call in self.calls}), 2)
        self.assertEqual(len({w.local_dir for w in self.workspaces}), 2)
        self.assertEqual(len({w.remote_dir for w in self.workspaces}), 2)
        self.assertEqual(len(self.stops), 2)
        for entry in result.results:
            self.assertEqual(Path(entry.result.cap_path).read_text(), entry.target.bssid)
        self.assertTrue(any(isinstance(u, ParallelProgress) and u.active == 2 for u in self.updates))

    def test_mixed_band_and_duplicate_targets_assigned_once(self):
        assignments, rejected = assign_targets(self.radios, (point(), point(), point(2, band="5G", channel=36)))
        self.assertFalse(rejected)
        self.assertEqual(assignments["phy0"], (point(),))
        self.assertEqual(assignments["phy1"][0].band, "5G")
        with self.assertRaises(ValueError):
            assign_targets(self.radios, (point(), replace(point(), channel=11)))
        with self.assertRaises(ValueError):
            assign_targets((self.radios[0], self.radios[0]), (point(),))

    def test_single_radio_fallback_runs_targets_once_sequentially(self):
        with patch(MODULE + ".discover_idle_radios", return_value=((self.radios[0],), ())):
            result = self.run_capture()
        self.assertEqual(len(result.results), 2)
        self.assertEqual({c[0] for c in self.calls}, {"phy0"})

    def test_one_lane_failure_does_not_erase_other_saved_result(self):
        self.barrier = Barrier(2)
        self.fail = "phy1"
        result = self.run_capture()
        self.assertEqual(len(result.results), 2)
        self.assertIsNotNone(result.results[0].result)
        self.assertTrue(Path(result.results[0].result.cap_path).exists())
        self.assertIn("one lane failed", result.results[1].error)

    def test_global_cancel_broadcast_stops_both_and_joins_threads(self):
        self.barrier = Barrier(2)
        self.cancel_capture = True
        result = self.run_capture()
        self.assertTrue(result.cancelled)
        self.assertEqual(len(self.stops), 2)

    def test_cleanup_timeout_keeps_saved_results_and_reports_failure(self):
        self.cleanup_fail = True
        result = self.run_capture()
        self.assertEqual(result.status, "failed")
        self.assertEqual(len(result.cleanup_errors), 2)
        self.assertTrue(all(Path(e.result.cap_path).exists() for e in result.results))

    def test_cancel_after_other_lane_saved_preserves_its_file(self):
        self.barrier = Barrier(2)
        self.wait_for_saved = Event()

        def progress(update):
            from modules.capture_services.backends.openwrt_backend import HandshakeTargetResult
            if isinstance(update, HandshakeTargetResult) and update.result:
                self.wait_for_saved.set()

        result = capture_parallel(self.backend, self.settings, (point(), point(2)), self.event, progress, Mock())
        self.assertTrue(result.cancelled)
        self.assertEqual(len(result.results), 1)
        self.assertTrue(Path(result.results[0].result.cap_path).exists())
        self.assertFalse(self.owned)
        self.assertFalse(any(t.name.startswith("WinBoxRadio") for t in threads()))

    def test_failed_lane_stops_its_remaining_targets_without_affecting_peer(self):
        self.fail = "phy1"
        result = self.run_capture((point(), point(2), point(3), point(4)))
        self.assertEqual(len(result.results), 3)
        self.assertEqual(len([c for c in self.calls if c[0] == "phy1"]), 1)
        self.assertEqual(len([c for c in self.calls if c[0] == "phy0"]), 2)

    def test_process_stop_failure_retains_exact_identity_and_remote_workspace(self):
        unit = _RadioBackend(self.backend.ssh_client, self.radios[0])
        workspace = SimpleNamespace(local_dir=Path(self.tmp.name), remote_dir="/tmp/owned")
        handle = RemoteProcessHandle(100, "1234", "fixture", "unique-session", "/tmp/owned")
        unit.process_manager.register(handle)
        with patch.object(unit.workspace_manager, "cleanup_remote") as cleanup:
            with self.assertRaises(RuntimeError):
                unit._finish_capture_task(workspace)
            cleanup.assert_not_called()
        self.assertIn("unique-session", (Path(self.tmp.name) / "owned-processes.json").read_text(encoding="utf-8"))
        self.assertEqual(unit.process_manager.handles(), (handle,))

    def test_no_idle_or_unsupported_target_never_creates_resources(self):
        with patch(MODULE + ".discover_idle_radios", return_value=((), ("busy",))):
            result = self.run_capture()
        self.assertEqual(result.status, "idle_radio_unavailable")
        self.assertFalse(self.calls)
        assignments, rejected = assign_targets(self.radios, (point(channel=11),))
        self.assertFalse(assignments)
        self.assertEqual(rejected[0].error_code, "idle_radio_unavailable")

    def test_cancel_before_start_has_no_worker_and_empty_scope_refused(self):
        self.event.set()
        self.assertTrue(self.run_capture().cancelled)
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):
            capture_parallel(self.backend, self.settings, (), self.event, Mock(), Mock())

    def test_fixed_phy_recheck_cannot_select_another_busy_resource(self):
        unit = _RadioBackend(self.backend.ssh_client, self.radios[0])
        self.owned["phy0"] = "external_sta"
        with self.assertRaises(RuntimeError):
            unit._find_scan_radio("2.4G", self.event, 6, True)
        self.assertEqual(self.owned, {"phy0": "external_sta"})


class CapabilityAndTransferTests(unittest.TestCase):
    def test_runtime_defers_quit_until_capture_worker_cleanup(self):
        from modules.desktop_shell.resident_runtime import ResidentRuntime

        runtime = SimpleNamespace(_capture_service=SimpleNamespace(is_busy=True), _crack_service=None,
                                  tray_controller=Mock(), main_window=None)
        with patch("modules.desktop_shell.resident_runtime.QApplication.instance") as application:
            ResidentRuntime._finish_exit(runtime)
            application.assert_not_called()
            runtime.tray_controller.close.assert_not_called()
            runtime._capture_service.is_busy = False
            ResidentRuntime._finish_exit(runtime)
            runtime.tray_controller.close.assert_called_once()
            application.return_value.quit.assert_called_once()

    def test_parallel_setting_normalization_and_request_freezing(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        from modules.capture_services.auto_handshake import AutoHandshakeRequest

        manager = CaptureSettingsManager()
        self.assertFalse(manager.normalize({})["openwrt"]["auto_parallel_radios"])
        for value, expected in (("true", True), ("false", False), (None, False), (True, True)):
            settings = manager.normalize({"openwrt": {"auto_parallel_radios": value}})["openwrt"]
            self.assertIs(settings["auto_parallel_radios"], expected)
            request = AutoHandshakeRequest.from_selection((point(),), settings)
            settings["auto_parallel_radios"] = not expected
            self.assertIs(request.parallel_radios, expected)
            self.assertIs(request.backend_settings()["auto_parallel_radios"], expected)

    def test_capability_read_excludes_busy_unknown_disabled_and_unrelated_bands(self):
        runner = Mock()
        text = "Supported interface modes:\n * monitor\nBand 1:\n * 2412 MHz [1]\n * 5180 MHz [36]\n * 2462 MHz [11] (disabled)\n * 5955 MHz [1]\n"
        runner.run.side_effect = [RemoteCommandResult("list", 0, "phy0 phy1 phy2"),
                                  RemoteCommandResult("idle", 0, "busy"),
                                  RemoteCommandResult("idle", 0, "idle"),
                                  RemoteCommandResult("cap", 0, text),
                                  RemoteCommandResult("idle", 0, "idle"),
                                  RemoteCommandResult("cap", 0, "unknown")]
        radios, notes = discover_idle_radios(runner, Event())
        self.assertEqual(radios, (RadioCapability("phy1", frozenset({("2.4G", 1), ("5G", 36)})),))
        self.assertEqual(len(notes), 2)

    def test_inventory_timeout_is_not_accepted(self):
        runner = Mock()
        runner.run.return_value = RemoteCommandResult("list", 0, "phy0", timed_out=True)
        with self.assertRaises(RuntimeError):
            discover_idle_radios(runner, Event())

    def test_transfer_lock_covers_whole_transaction_and_cancelled_waiter(self):
        ssh, entered, release, cancelled = OpenWrtSshClient(), Event(), Event(), Event()

        def first():
            with ssh.transfer():
                entered.set()
                self.assertTrue(release.wait(3))

        with ThreadPoolExecutor(max_workers=2) as pool:
            one = pool.submit(first)
            self.assertTrue(entered.wait(2))
            cancelled.set()
            with self.assertRaises(InterruptedError):
                with ssh.transfer(cancelled):
                    self.fail("cancelled waiter acquired SFTP")
            with self.assertRaises(TimeoutError):
                with ssh.transfer(timeout=0.02):
                    self.fail("busy transfer lock was bypassed")
            release.set()
            one.result(2)
        with ssh.transfer(timeout=0.1):
            pass

    def test_deadline_and_cancel_share_one_event_interface(self):
        parent = Event()
        child = _DeadlineEvent(parent, 5)
        self.assertFalse(child.is_set())
        parent.set()
        self.assertTrue(child.is_set())
        parent.clear()
        child.deadline = time.monotonic() - 1
        self.assertTrue(child.is_set())


class SshExecCancelTests(unittest.TestCase):
    """通道打开阻塞时取消/超时必须快速返回，不傻等多秒。"""

    def _client(self, behavior="ok"):
        ssh = OpenWrtSshClient()
        entered, release = Event(), Event()
        channel = Mock()
        stdout = Mock(channel=channel)
        channel.makefile.return_value = stdout

        def open_session(timeout=15):
            if behavior == "block":
                entered.set()
                release.wait(timeout + 5)
            elif behavior == "hang":
                release.wait(timeout + 5)
            return channel

        client = SimpleNamespace(
            get_transport=lambda: SimpleNamespace(is_active=lambda: True, open_session=open_session),
            close=Mock(),
        )
        ssh._client = client
        return ssh, entered, release, client

    def test_cancel_during_channel_open_returns_fast(self):
        ssh, entered, release, _client = self._client("block")
        event = Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(ssh.exec_command, "iw dev", 15, event)
            self.assertTrue(entered.wait(3))
            event.set()
            with self.assertRaisesRegex(RuntimeError, "已取消"):
                future.result(3)
        release.set()

    def test_channel_open_timeout_is_bounded(self):
        ssh, _entered, release, _client = self._client("hang")
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            ssh.exec_command("iw dev", 1)
        self.assertLess(time.monotonic() - started, 5)
        release.set()

    def test_success_returns_streams(self):
        ssh, _entered, _release, _client = self._client("ok")
        stdin, stdout, _stderr, channel = ssh.exec_command("echo hi", 15)
        channel.settimeout.assert_any_call(0.2)
        self.assertIsNotNone(stdin)
        self.assertIsNotNone(stdout)

    def test_sftp_cancel_keeps_connection(self):
        from modules.capture_services.openwrt.ssh_client import OpenWrtSshClient as Client
        ssh = Client()
        release = Event()
        client = SimpleNamespace(
            get_transport=lambda: SimpleNamespace(is_active=lambda: True,
                open_session=Mock(side_effect=lambda **kwargs: (release.wait(3), Mock())[1])),
            close=Mock(),
        )
        ssh._client = client
        event = Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(ssh.open_sftp, 10, event)
            time.sleep(0.2)
            event.set()
            with self.assertRaisesRegex(RuntimeError, "已取消"):
                future.result(3)
        client.close.assert_not_called()
        self.assertTrue(ssh.connected)
        release.set()


if __name__ == "__main__":
    unittest.main()
