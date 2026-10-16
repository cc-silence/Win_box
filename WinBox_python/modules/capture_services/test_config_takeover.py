"""配置接管与进程清理的离线事务边界回归，不执行设备命令。"""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

from modules.capture_services.openwrt.command_runner import RemoteCommandResult
from modules.capture_services.openwrt.radio_takeover import OpenWrtRadioTakeover, RadioTakeoverRecord
from modules.capture_services.openwrt.remote_process import RemoteProcessManager, RemoteProcessHandle
from modules.capture_services.openwrt.session_journal import SessionJournal
from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend


class ConfigTakeoverTests(unittest.TestCase):
    def setUp(self):
        self.identity = patch('modules.capture_services.openwrt.ssh_client.OpenWrtSshClient.host_fingerprint',
                              new_callable=PropertyMock, return_value='SHA256:fixture')
        self.identity.start()
        self.addCleanup(self.identity.stop)
        self.monitor = patch('modules.capture_services.openwrt.radio_takeover.probe_monitor_capability',
                             return_value=(True, ''))
        self.monitor.start()
        self.addCleanup(self.monitor.stop)
        self.record = RadioTakeoverRecord("s", "radio0", "phy0", ("ap0",), "a" * 32)
        self.owner = OpenWrtRadioTakeover(Mock())
        self.owner._config_command = Mock()
        self.owner._phy_interfaces = Mock(return_value=("ap0",))
        self.owner._wait_phy_interfaces = Mock(return_value=())

    def test_prepare_does_not_disable(self):
        record = self.owner.prepare_config_takeover("phy0", "radio0", "s")
        self.assertEqual(record.interfaces, ("ap0",))
        self.assertEqual(len(record.config_token), 32)
        self.assertEqual(self.owner._config_command.call_args.args[0], "takeover_prepare")
        self.assertIsNone(self.owner.pending_record)

    def test_unknown_or_unsupported_monitor_never_prepares_or_disables(self):
        for supported in (None, False):
            with self.subTest(supported=supported), patch(
                    'modules.capture_services.openwrt.radio_takeover.probe_monitor_capability',
                    return_value=(supported, 'unavailable')):
                with self.assertRaises(RuntimeError):
                    self.owner.prepare_config_takeover('phy0', 'radio0', 's')
                self.owner._phy_interfaces.assert_not_called()
                self.owner._config_command.assert_not_called()
                self.assertIsNone(self.owner.pending_record)

    @staticmethod
    def _mapping_snapshot(status):
        return (
            "wireless.radio0=wifi-device\n"
            "wireless.radio0.path='platform/soc/18000000.wifi'\n"
            "wireless.radio0.band='2g'\n"
            "wireless.radio1=wifi-device\n"
            "wireless.radio1.path='platform/soc/18000000.wifi+1'\n"
            "wireless.radio1.band='5g'\n"
            "__WINBOX_SNAP_IWDEV__\n"
            "phy#1\n\tInterface phy1-ap0\n\t\taddr 00:11:22:33:44:55\n"
            "phy#0\n\tInterface phy0-ap0\n\t\taddr 00:11:22:33:44:66\n"
            "__WINBOX_SNAP_WIFISTATUS__\n" + json.dumps(status)
        )

    def test_runtime_interface_mapping_beats_misleading_device_path(self):
        snapshot = self._mapping_snapshot({
            "radio0": {"interfaces": [{"ifname": "phy0-ap0"}]},
            "radio1": {"interfaces": [{"ifname": "phy1-ap0"}]},
        })
        self.assertEqual(self.owner.resolve_radio("phy1", snapshot, expected_band="5G"), "radio1")
        self.assertEqual(self.owner.resolve_phy("radio0", snapshot), ("phy0", ("phy0-ap0",)))
        self.owner.command_runner.run.assert_not_called()

    def test_mapping_rejects_wrong_band_and_ambiguous_runtime_owner(self):
        wrong = self._mapping_snapshot({
            "radio0": {"interfaces": [{"ifname": "phy1-ap0"}]},
            "radio1": {"interfaces": [{"ifname": "phy0-ap0"}]},
        })
        with self.assertRaisesRegex(RuntimeError, "频段"):
            self.owner.resolve_radio("phy1", wrong, expected_band="5G")
        ambiguous = self._mapping_snapshot({
            "radio0": {"interfaces": [{"ifname": "phy1-ap0"}]},
            "radio1": {"interfaces": [{"ifname": "phy1-ap0"}]},
        })
        with self.assertRaisesRegex(RuntimeError, "唯一"):
            self.owner.resolve_radio("phy1", ambiguous, expected_band="5G")

    def test_disable_failure_retains_record(self):
        self.owner._config_command.side_effect = TimeoutError("reply lost")
        with self.assertRaises(TimeoutError):
            self.owner.takeover_prepared(self.record)
        self.assertEqual(self.owner.pending_record, self.record)

    def test_remaining_interface_rejects_capture(self):
        self.owner._wait_phy_interfaces.return_value = ("ap0",)
        with self.assertRaises(RuntimeError):
            self.owner.takeover_prepared(self.record)
        self.assertEqual(self.owner.pending_record, self.record)

    def test_restore_waits_for_interfaces_before_releasing_record(self):
        self.owner.pending_record = self.record
        with self.assertRaises(RuntimeError):
            self.owner.restore(self.record)
        self.assertEqual(self.owner.pending_record, self.record)
        self.owner._wait_phy_interfaces.return_value = ("ap0",)
        self.assertTrue(self.owner.restore(self.record))
        self.assertIsNone(self.owner.pending_record)
        self.assertEqual(self.owner._config_command.call_args.args[0], "takeover_restore")

    def test_restore_survives_transient_phy_absence_after_enable(self):
        """复现真机：恢复命令已下发、接口重建中 `iw dev` 暂无 phy，不能秒判丢失。"""
        owner = OpenWrtRadioTakeover(Mock())
        owner._config_command = Mock()
        owner.pending_record = self.record
        absent = RuntimeError("在路由器上找不到 phy0，不能安全接管无线网卡。")
        owner._phy_interfaces = Mock(side_effect=[absent, absent, ("ap0",)])
        with patch("modules.capture_services.openwrt.radio_takeover.time.sleep"):
            self.assertTrue(owner.restore(self.record))
        self.assertIsNone(owner.pending_record)
        self.assertEqual(owner._phy_interfaces.call_count, 3)

    def test_restore_absence_until_timeout_reports_not_returned(self):
        """phy 到超时仍缺席才报“未完全回来”，不再把等待中的缺席当丢失。"""
        owner = OpenWrtRadioTakeover(Mock())
        owner._config_command = Mock()
        owner.pending_record = self.record
        owner._phy_interfaces = Mock(
            side_effect=RuntimeError("在路由器上找不到 phy0，不能安全接管无线网卡。"))
        owner.command_runner.run = Mock(return_value=RemoteCommandResult("wifi", 0))
        with patch("modules.capture_services.openwrt.radio_takeover.time.monotonic",
                   side_effect=[0, 100, 200, 300]), patch(
                        "modules.capture_services.openwrt.radio_takeover.time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "未完全回来"):
                owner.restore(self.record)
        self.assertEqual(owner.pending_record, self.record)
        names = [call.args[0] for call in owner.command_runner.run.call_args_list]
        self.assertEqual(names, ["wifi_down_retry", "wifi_up_retry"])

    def test_failed_local_journal_never_disables(self):
        backend = OpenWrtCaptureBackend()
        backend.radio_takeover = Mock()
        backend.radio_takeover.snapshot_wireless.return_value = "wireless.radio0=wifi-device"
        backend.radio_takeover.resolve_radio.return_value = "radio0"
        backend.radio_takeover.prepare_config_takeover.return_value = self.record
        with tempfile.TemporaryDirectory() as directory:
            workspace = SimpleNamespace(local_dir=Path(directory), remote_dir="/tmp/fixture")
            original_write = Path.write_text
            def write(path, *args, **kwargs):
                if path.name.startswith("takeover-journal"):
                    raise OSError("disk full")
                return original_write(path, *args, **kwargs)
            with patch.object(Path, "write_text", write), self.assertRaises(RuntimeError):
                backend._takeover_phy_for_session(workspace, "s", "phy0", None)
        backend.radio_takeover.takeover_prepared.assert_not_called()

    def test_journal_exists_before_disable(self):
        backend = OpenWrtCaptureBackend()
        backend.radio_takeover = Mock()
        backend._notify_signal_changed = Mock()
        backend.radio_takeover.snapshot_wireless.return_value = "wireless.radio0=wifi-device"
        backend.radio_takeover.resolve_radio.return_value = "radio0"
        backend.radio_takeover.prepare_config_takeover.return_value = self.record
        with tempfile.TemporaryDirectory() as directory:
            workspace = SimpleNamespace(local_dir=Path(directory), remote_dir="/tmp/fixture")
            def disable(record, event):
                data = json.loads((workspace.local_dir / "takeover-journal.json").read_text(encoding="utf-8"))
                self.assertEqual(data["config_token"], record.config_token)
                self.assertEqual(data["phy"], record.phy)
                self.assertEqual(data["device_fingerprint"], 'SHA256:fixture')
            backend.radio_takeover.takeover_prepared.side_effect = disable
            backend._takeover_phy_for_session(workspace, "s", "phy0", None)

    def test_signal_inventory_acknowledged_after_disable_before_capture_returns(self):
        backend = OpenWrtCaptureBackend()
        backend.radio_takeover = Mock()
        backend.radio_takeover.snapshot_wireless.return_value = "wireless.radio0=wifi-device"
        backend.radio_takeover.resolve_radio.return_value = "radio0"
        backend.radio_takeover.prepare_config_takeover.return_value = self.record
        order = []
        backend.radio_takeover.takeover_prepared.side_effect = lambda *_: order.append("disabled")
        backend.signal_refresh_callback = lambda _event: order.append("refreshed") or True
        with tempfile.TemporaryDirectory() as directory:
            workspace = SimpleNamespace(local_dir=Path(directory), remote_dir="/tmp/fixture")
            backend._takeover_phy_for_session(
                workspace, "s", "phy0", None, expected_band="2.4G")
        self.assertEqual(order, ["disabled", "refreshed"])
        backend.radio_takeover.resolve_radio.assert_called_once_with(
            "phy0", "wireless.radio0=wifi-device", None, expected_band="2.4G")

    def test_missing_signal_refresh_ack_stops_before_capture(self):
        backend = OpenWrtCaptureBackend()
        backend.radio_takeover = Mock()
        backend.radio_takeover.snapshot_wireless.return_value = "wireless.radio0=wifi-device"
        backend.radio_takeover.resolve_radio.return_value = "radio0"
        backend.radio_takeover.prepare_config_takeover.return_value = self.record
        backend.signal_refresh_callback = Mock(return_value=False)
        with tempfile.TemporaryDirectory() as directory:
            workspace = SimpleNamespace(local_dir=Path(directory), remote_dir="/tmp/fixture")
            with self.assertRaisesRegex(RuntimeError, "未完成同步"):
                backend._takeover_phy_for_session(workspace, "s", "phy0", None)
        backend.radio_takeover.takeover_prepared.assert_called_once()

    def test_reconnect_uses_config_restore_not_legacy_up(self):
        backend = OpenWrtCaptureBackend()
        backend.radio_takeover = Mock()
        backend.command_runner = Mock()
        journal = SessionJournal("s", "handshake", "/tmp/fixture", radio="radio0",
            interfaces=("ap0",), phy="phy0", config_token="a" * 32, device_fingerprint="SHA256:fixture")
        journal = SessionJournal.from_dict(journal.to_dict())
        self.assertIsNone(backend._recover_single_takeover(journal, None))
        backend.radio_takeover.restore.assert_called_once_with(self.record, None)
        backend.command_runner.run.assert_not_called()

    def test_config_conflict_keeps_pending_record(self):
        owner = OpenWrtRadioTakeover(Mock())
        owner._config_lua = "lua"
        owner.pending_record = self.record
        owner.command_runner.run.return_value = RemoteCommandResult("restore", 0,
            '{"ok":false,"code":"changed"}')
        with self.assertRaises(RuntimeError):
            owner.restore(self.record)
        self.assertEqual(owner.pending_record, self.record)


class ProcessStopTests(unittest.TestCase):
    def test_integer_wait_and_exit_confirmation(self):
        runner = Mock()
        runner.run.return_value = RemoteCommandResult("stop", 0)
        manager = RemoteProcessManager(runner)
        handle = RemoteProcessHandle(123, "456", "fixture", "s", "/tmp/fixture")
        manager.register(handle)
        self.assertTrue(manager.stop(handle))
        command = runner.run.call_args.args[1]
        self.assertNotIn("sleep 0.", command)
        self.assertIn("sleep 1", command)
        self.assertTrue(command.endswith("! " + manager._identity_test(handle)))
        self.assertEqual(manager.handles(), ())

    def test_timeout_cancel_and_nonzero_keep_handle(self):
        for result in (RemoteCommandResult("stop", 1), RemoteCommandResult("stop", 0, timed_out=True),
                       RemoteCommandResult("stop", 0, cancelled=True)):
            runner = Mock(); runner.run.return_value = result
            manager = RemoteProcessManager(runner)
            handle = RemoteProcessHandle(123, "456", "fixture", "s", "/tmp/fixture")
            manager.register(handle)
            with self.assertRaises(RuntimeError):
                manager.stop(handle)
            self.assertEqual(manager.handles(), (handle,))


class ProcessSupervisionTests(unittest.TestCase):
    """长连接值守：平时零通道、有界复核、有界重试；远端全部 mock。"""

    def setUp(self):
        self.runner = Mock()
        self.manager = RemoteProcessManager(self.runner)
        self.handle = RemoteProcessHandle(123, "456", "fixture", "s", "/tmp/fixture")
        self.manager.register(self.handle)

    @staticmethod
    def _channel(exited=False):
        channel = Mock()
        channel.exit_status_ready.return_value = exited
        return channel

    def _streams(self, channel):
        return (Mock(), Mock(), Mock(), channel)

    def test_supervised_running_costs_no_new_channel(self):
        channel = self._channel(exited=False)
        self.runner.ssh_client.exec_command.return_value = self._streams(channel)
        self.assertTrue(self.manager.supervise(self.handle))
        self.runner.run = Mock()
        for _ in range(3):
            self.assertTrue(self.manager.is_running(self.handle))
        self.runner.run.assert_not_called()

    def test_mock_or_dead_supervisor_falls_back_to_identity_check(self):
        # Mock 通道（exit_status_ready 非 False）建不上值守，走老路。
        channel = Mock()
        channel.exit_status_ready.return_value = Mock()
        self.runner.ssh_client.exec_command.return_value = self._streams(channel)
        self.assertFalse(self.manager.supervise(self.handle))
        self.runner.run = Mock(return_value=RemoteCommandResult("poll", 0))
        self.assertTrue(self.manager.is_running(self.handle))
        self.runner.run.assert_called_once()

    def test_exited_supervisor_rechecks_once_and_reports_truth(self):
        channel = self._channel(exited=False)
        self.runner.ssh_client.exec_command.return_value = self._streams(channel)
        self.assertTrue(self.manager.supervise(self.handle))
        channel.exit_status_ready.return_value = True
        self.runner.run = Mock(return_value=RemoteCommandResult("poll", 0))
        self.assertTrue(self.manager.is_running(self.handle))
        self.runner.run = Mock(return_value=RemoteCommandResult("poll", 1))
        self.assertFalse(self.manager.is_running(self.handle))

    def test_periodic_recheck_uses_new_channel(self):
        channel = self._channel(exited=False)
        self.runner.ssh_client.exec_command.return_value = self._streams(channel)
        self.assertTrue(self.manager.supervise(self.handle))
        record = self.manager._supervisors[self.handle.session_id]
        record[2] -= 3600
        self.runner.run = Mock(return_value=RemoteCommandResult("poll", 0))
        self.assertTrue(self.manager.is_running(self.handle))
        self.runner.run.assert_called_once()

    def test_exec_confirm_timeout_retried_once_then_success(self):
        from modules.capture_services.openwrt.ssh_client import SshChannelTimeout

        self.runner.run = Mock(side_effect=[
            SshChannelTimeout("command", "exec_request", 5),
            RemoteCommandResult("poll", 0),
        ])
        with patch("modules.capture_services.openwrt.remote_process.time.sleep"):
            self.assertTrue(self.manager.is_running(self.handle))
        self.assertEqual(self.runner.run.call_count, 2)

    def test_double_exec_timeout_still_fails_and_open_timeout_never_retried(self):
        from modules.capture_services.openwrt.ssh_client import SshChannelTimeout

        self.runner.run = Mock(side_effect=SshChannelTimeout("command", "exec_request", 5))
        with patch("modules.capture_services.openwrt.remote_process.time.sleep"):
            with self.assertRaises(SshChannelTimeout):
                self.manager.is_running(self.handle)
        self.assertEqual(self.runner.run.call_count, 2)
        self.runner.run = Mock(side_effect=SshChannelTimeout("command", "channel_open", 8))
        with patch("modules.capture_services.openwrt.remote_process.time.sleep") as slept:
            with self.assertRaises(SshChannelTimeout):
                self.manager.is_running(self.handle)
        self.assertEqual(self.runner.run.call_count, 1)
        slept.assert_not_called()

    def test_stop_closes_supervisor_and_forgets(self):
        channel = self._channel(exited=False)
        self.runner.ssh_client.exec_command.return_value = self._streams(channel)
        self.assertTrue(self.manager.supervise(self.handle))
        self.runner.run = Mock(return_value=RemoteCommandResult("stop", 0))
        self.assertTrue(self.manager.stop(self.handle))
        channel.close.assert_called_once()
        self.assertEqual(self.manager.handles(), ())
        self.assertFalse(self.manager.is_running(self.handle))

    def test_start_survives_supervision_failure(self):
        self.runner.run = Mock(return_value=RemoteCommandResult("start", 0, "123 456"))
        self.runner.ssh_client.exec_command.side_effect = RuntimeError("dropbear busy")
        handle = self.manager.start("fixture", "sleep 60", "s", "/tmp/fixture")
        self.assertEqual((handle.pid, handle.start_token), (123, "456"))
        self.runner.run = Mock(return_value=RemoteCommandResult("poll", 0))
        self.assertTrue(self.manager.is_running(handle))

    def test_restore_recycles_radio_once_when_reload_leaves_no_interface(self):
        owner = OpenWrtRadioTakeover(Mock())
        owner._config_command = Mock()
        owner._wait_phy_interfaces = Mock(side_effect=[(), ("phy1-ap0",)])
        owner.command_runner.run = Mock(return_value=RemoteCommandResult("wifi", 0))
        record = RadioTakeoverRecord("s", "radio1", "phy1", ("phy1-ap0",), "b" * 32)
        owner.pending_record = record
        self.assertTrue(owner.restore(record))
        self.assertIsNone(owner.pending_record)
        names = [call.args[0] for call in owner.command_runner.run.call_args_list]
        self.assertEqual(names, ["wifi_down_retry", "wifi_up_retry"])
        waits = [call.args[3] for call in owner._wait_phy_interfaces.call_args_list]
        self.assertEqual(waits, ["verify_takeover_restored", "verify_takeover_recycled"])

    def test_restore_reports_recycle_when_interfaces_never_return(self):
        owner = OpenWrtRadioTakeover(Mock())
        owner._config_command = Mock()
        owner._wait_phy_interfaces = Mock(return_value=())
        owner.command_runner.run = Mock(return_value=RemoteCommandResult("wifi", 0))
        record = RadioTakeoverRecord("s", "radio1", "phy1", ("phy1-ap0",), "b" * 32)
        owner.pending_record = record
        with self.assertRaisesRegex(RuntimeError, "关闭再启用"):
            owner.restore(record)
        self.assertEqual(owner.pending_record, record)

    def test_legacy_restore_recycles_before_giving_up(self):
        owner = OpenWrtRadioTakeover(Mock())
        owner._wait_phy_interfaces = Mock(side_effect=[(), ("phy1-ap0",)])
        owner.command_runner.run = Mock(return_value=RemoteCommandResult("wifi", 0))
        record = RadioTakeoverRecord("s", "radio1", "phy1", ("phy1-ap0",))
        self.assertTrue(owner.restore(record))
        names = [call.args[0] for call in owner.command_runner.run.call_args_list]
        self.assertEqual(names[0], "wifi_up_radio")
        self.assertEqual(names[1:], ["wifi_down_retry", "wifi_up_retry"])

    def test_reap_force_list_skips_age_check_and_sanitizes(self):
        self.runner.run = Mock(return_value=RemoteCommandResult("reap", 0, "reaped=3\n"))
        self.assertEqual(self.manager.reap_stale_processes(force_sids={"abc123", "../evil"}), 3)
        command = self.runner.run.call_args.args[1]
        self.assertIn("for sid in abc123", command)
        self.assertNotIn("evil", command)

    def test_reap_uses_only_confirmed_finished_sessions_without_killall(self):
        self.runner.run = Mock(return_value=RemoteCommandResult("reap", 0, "reaped=2\n"))
        self.assertEqual(self.manager.reap_stale_processes(), 2)
        command = self.runner.run.call_args.args[1]
        self.assertNotIn("killall", command)
        self.assertNotIn("pkill", command)
        self.assertNotIn("mmin", command)
        self.assertNotIn("for d in /tmp/winbox-capture/*/", command)
        for marker in ("winbox-capture", "airodump-ng", "hcxdumptool", "reaver"):
            self.assertIn(marker, command)

    def test_reap_never_raises_and_parses_zero(self):
        self.runner.run = Mock(side_effect=RuntimeError("ssh gone"))
        self.assertEqual(self.manager.reap_stale_processes(), 0)
        self.runner.run = Mock(return_value=RemoteCommandResult("reap", 1, "reaped=2\n"))
        self.assertEqual(self.manager.reap_stale_processes(), 0)
        self.runner.run = Mock(return_value=RemoteCommandResult("reap", 0, "nothing here\n"))
        self.assertEqual(self.manager.reap_stale_processes(), 0)

    def test_start_watchdog_kills_only_matching_pid(self):
        self.runner.run = Mock(return_value=RemoteCommandResult("start", 0, "123 456"))
        handle = self.manager.start("fixture", "sleep 60", "s", "/tmp/fixture", max_runtime=400)
        self.assertEqual((handle.pid, handle.start_token), (123, "456"))
        command = self.runner.run.call_args.args[1]
        self.assertIn("sleep 400", command)
        self.assertIn("kill -9 $pid", command)
        # 看门狗自身重定向，不占原命令管道；身份对不上不杀，防 PID 复用误伤。
        self.assertIn("</dev/null >/dev/null 2>&1", command)
        self.assertIn('= "$token"', command)

    def test_start_without_watchdog_keeps_old_command(self):
        self.runner.run = Mock(return_value=RemoteCommandResult("start", 0, "123 456"))
        self.manager.start("fixture", "sleep 60", "s", "/tmp/fixture")
        command = self.runner.run.call_args.args[1]
        self.assertNotIn("; ( sleep", command)
        self.assertTrue(command.rstrip().endswith('"$token"'))
        self.runner.run = Mock(return_value=RemoteCommandResult("start", 0, "123 456"))
        self.manager.start("fixture", "sleep 60", "s", "/tmp/fixture", max_runtime="bad")
        self.assertNotIn("; ( sleep", self.runner.run.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
