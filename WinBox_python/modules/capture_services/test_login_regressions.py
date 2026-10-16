"""登录后刷新与设备恢复隔离回归；所有远端边界均使用替身。"""

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PySide6.QtCore import QObject, Signal

from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend
from modules.capture_services.openwrt.signal_commands import signal_command
from modules.capture_services.openwrt.signal_manager import RouterSignalManager, SignalError
from modules.capture_services.openwrt.session_journal import SessionJournal
from modules.capture_services.openwrt.command_runner import RemoteCommandResult
from modules.capture_services.router_signal_service import RouterSignalService
from modules.capture_services.openwrt.signal_models import SignalInventory
from modules.capture_services.openwrt.signal_models import RouterSignal


class _SignalController(QObject):
    stateChanged = Signal(str, str, str)
    busy = False


class _SignalOwner(QObject):
    openwrtSnapshotChanged = Signal(object)

    def __init__(self):
        super().__init__()
        self.openwrt_backend = SimpleNamespace(command_runner=Mock())
        self.task_controller = _SignalController()
        self._shutting_down = False


class LoginRegressionTests(unittest.TestCase):
    def test_normal_commands_exclude_takeover_body(self):
        for action in ('read', 'change'):
            command = signal_command(action)
            self.assertNotIn('local function takeover_config', command)
            self.assertLess(len(command.encode('utf-8')), 8192)
        self.assertIn('local function takeover_config', signal_command('takeover_prepare'))

    def test_exceptions_preserve_cause_without_false_disconnect(self):
        for connected, error, expected in (
            (True, TimeoutError('secret'), 'transport'),
            (True, ValueError('secret'), 'transport'),
            (False, RuntimeError('secret'), 'disconnected'),
            (False, InterruptedError('secret'), 'cancelled'),
        ):
            for staged in (False, True):
                with self.subTest(connected=connected, error=type(error), staged=staged):
                    runner = Mock(ssh_client=SimpleNamespace(connected=connected))
                    runner.run.side_effect = error
                    owner = RouterSignalManager(runner)
                    with self.assertRaises(SignalError) as caught:
                        if staged:
                            owner._execute_stage('fixture', 'unused', 1, None, 'stage')
                        else:
                            owner._execute('fixture', 'unused', 1, None)
                    self.assertEqual(caught.exception.code, expected)
                    self.assertIs(caught.exception.__cause__, error)
                    self.assertNotIn('secret', str(caught.exception))

    def test_cancelled_result_is_not_disconnect(self):
        runner = Mock()
        runner.run.return_value = RemoteCommandResult('fixture', -1, cancelled=True)
        with self.assertRaises(SignalError) as caught:
            RouterSignalManager(runner)._execute('fixture', 'unused', 1, None)
        self.assertEqual(caught.exception.code, 'cancelled')

    def test_fresh_own_finished_session_replays_immediately(self):
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=True, host_fingerprint='SHA256:current')
        backend._recover_single_takeover = Mock(return_value=None)
        backend._audit_recovered_takeover = Mock(return_value='')
        backend._finished_sessions = {'ours'}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, fingerprint in (('ours', 'SHA256:current'), ('foreign', 'SHA256:current')):
                journal = SessionJournal(name, 'handshake', '/tmp/fixture', radio='radio0',
                                         interfaces=('ap0',), device_fingerprint=fingerprint)
                path = root / ('takeover-journal-' + name + '.json')
                path.write_text(json.dumps(journal.to_dict()), encoding='utf-8')
            with patch('modules.capture_services.backends.openwrt_backend.local_session_root', return_value=root):
                backend._recover_crashed_takeovers(None)
            backend._recover_single_takeover.assert_called_once()
            self.assertEqual(backend._recover_single_takeover.call_args.args[0].session_id, 'ours')
            remaining = sorted(path.name for path in root.glob('*.json'))
            self.assertEqual(remaining, ['takeover-journal-foreign.json'])

    def test_finish_registers_session_for_immediate_replay(self):
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=False)
        workspace = SimpleNamespace(session_id='s9', local_dir=Mock(), remote_dir='/tmp/x')
        with patch('modules.capture_services.local_cache_cleanup.acknowledge_session'):
            with self.assertRaises(Exception):
                backend._finish_capture_task(workspace)
        self.assertIn('s9', backend._finished_sessions)
        self.assertTrue(backend._is_own_finished_session(
            SimpleNamespace(read_text=lambda **kwargs: '{"session_id": "s9"}')))
        self.assertFalse(backend._is_own_finished_session(
            SimpleNamespace(read_text=lambda **kwargs: '{"session_id": "other"}')))
        def _broken(**kwargs):
            raise OSError('gone')
        self.assertFalse(backend._is_own_finished_session(
            SimpleNamespace(read_text=_broken)))
        self.assertFalse(backend._is_own_finished_session(
            SimpleNamespace(read_text=_broken)))

    def test_recovery_only_runs_for_matching_device(self):
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=True, host_fingerprint='SHA256:current')
        backend._recover_single_takeover = Mock(return_value=None)
        backend._audit_recovered_takeover = Mock(return_value='')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, fingerprint in (('legacy', ''), ('foreign', 'SHA256:other'), ('ours', 'SHA256:current')):
                journal = SessionJournal(name, 'handshake', '/tmp/fixture', radio='radio0',
                                         interfaces=('ap0',), device_fingerprint=fingerprint)
                path = root / ('takeover-journal-' + name + '.json')
                path.write_text(json.dumps(journal.to_dict()), encoding='utf-8')
                os.utime(path, (1, 1))
            with patch('modules.capture_services.backends.openwrt_backend.local_session_root', return_value=root):
                backend._recover_crashed_takeovers(None)
            backend._recover_single_takeover.assert_called_once()
            self.assertEqual(backend._recover_single_takeover.call_args.args[0].session_id, 'ours')
            self.assertEqual(len(list(root.glob('*.json'))), 2)

    def test_direct_recovery_rejects_unknown_or_other_device(self):
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=True, host_fingerprint='SHA256:current')
        backend.command_runner = Mock()
        backend.radio_takeover = Mock()
        for identity in ('', 'SHA256:other'):
            journal = SessionJournal('fixture', 'handshake', '/tmp/fixture', radio='radio0',
                                     interfaces=('ap0',), device_fingerprint=identity)
            self.assertIsNotNone(backend._recover_single_takeover(journal, None))
        backend.command_runner.run.assert_not_called()
        backend.radio_takeover.restore.assert_not_called()

    def test_old_wrong_mapping_is_corrected_from_its_snapshot_before_restore(self):
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=True, host_fingerprint='SHA256:current')
        backend.radio_takeover = Mock()
        backend.radio_takeover.resolve_phy.return_value = ('phy0', ('phy0-ap0',))
        backend._recover_single_takeover = Mock(return_value=None)
        backend._audit_recovered_takeover = Mock(return_value='')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snapshot = root / 'wireless-snapshot-r1t0.txt'
            snapshot.write_text('redacted snapshot', encoding='utf-8')
            journal = SessionJournal(
                'fixture', 'handshake', '/tmp/fixture', radio='radio0',
                interfaces=('phy1-ap0',), phy='phy1', config_token='a' * 32,
                device_fingerprint='SHA256:current', backup_path=snapshot.name,
            )
            path = root / 'takeover-journal-r1t0.json'
            path.write_text(json.dumps(journal.to_dict()), encoding='utf-8')
            os.utime(path, (1, 1))
            with patch('modules.capture_services.backends.openwrt_backend.local_session_root',
                       return_value=root):
                backend._recover_crashed_takeovers(None)
        recovered = backend._recover_single_takeover.call_args.args[0]
        self.assertEqual((recovered.radio, recovered.phy, recovered.interfaces),
                         ('radio0', 'phy0', ('phy0-ap0',)))

    def test_missing_identity_blocks_takeover_before_any_remote_work(self):
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=True, host_fingerprint='')
        backend.radio_takeover = Mock()
        with self.assertRaises(RuntimeError):
            backend._takeover_phy_for_session(None, 'fixture', 'phy0', None)
        backend.radio_takeover.snapshot_wireless.assert_not_called()

    def test_recovery_cancelled_before_first_request(self):
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=True, host_fingerprint='SHA256:current')
        backend._recover_single_takeover = Mock()
        event = threading.Event()
        event.set()
        with patch('modules.capture_services.backends.openwrt_backend.local_session_root') as root:
            root.return_value.rglob.return_value = [Path('unused')]
            backend._recover_crashed_takeovers(event)
        backend._recover_single_takeover.assert_not_called()

    def test_repair_reloads_radio_without_touching_config(self):
        from modules.capture_services.openwrt.signal_manager import RouterSignalManager

        def row(**kwargs):
            values = {"section": "wifinet1", "ssid": "s", "mode": "ap", "radio": "radio1",
                      "band": "5g", "disabled": False, "radio_disabled": False, "running": "inactive"}
            values.update(kwargs)
            return RouterSignal(**values)

        inventory = SignalInventory(rows=(row(),))
        manager = RouterSignalManager(Mock())
        manager._run_command = Mock(return_value=RemoteCommandResult("repair", 0))
        healed = SignalInventory(rows=(row(running="active"),))
        manager.read = Mock(side_effect=[SignalInventory(rows=(row(),)), healed])
        self.assertEqual(manager.repair(inventory, "wifinet1", None), healed)
        command = manager._run_command.call_args.args[1]
        self.assertIn("wifi up", command)
        self.assertIn("radio1", command)
        self.assertNotIn("uci", command)

    def test_repair_timeout_is_honest_and_wrong_states_refused(self):
        from modules.capture_services.openwrt.signal_manager import RouterSignalManager

        def row(**kwargs):
            values = {"section": "wifinet1", "ssid": "s", "mode": "ap", "radio": "radio1",
                      "band": "5g", "disabled": False, "radio_disabled": False, "running": "inactive"}
            values.update(kwargs)
            return RouterSignal(**values)

        manager = RouterSignalManager(Mock())
        manager._run_command = Mock(return_value=RemoteCommandResult("repair", 0))
        manager.read = Mock(return_value=SignalInventory(rows=(row(),)))
        with patch("modules.capture_services.openwrt.signal_manager.time.sleep"):
            with self.assertRaises(SignalError) as caught:
                manager.repair(SignalInventory(rows=(row(),)), "wifinet1", None)
        self.assertEqual(caught.exception.code, "unconfirmed")
        for bad, code in ((row(disabled=True), "unsupported"),
                          (row(running="active"), "unsupported"),
                          (row(radio_disabled=True), "parent_disabled"),
                          (row(radio="lan;invalid"), "unsupported")):
            with self.subTest(bad=bad):
                with self.assertRaises(SignalError) as caught:
                    manager.repair(SignalInventory(rows=(bad,)), "wifinet1", None)
                self.assertEqual(caught.exception.code, code)
        with self.assertRaises(SignalError):
            manager.repair(SignalInventory(rows=()), "wifinet1", None)

    def test_worker_refresh_returns_after_snapshot_was_published(self):
        service = RouterSignalService(_SignalOwner())
        inventory = SignalInventory()
        service.manager.read = Mock(return_value=inventory)
        published = []
        service.snapshotChanged.connect(lambda snapshot: published.append(snapshot.inventory))
        self.assertTrue(service.refresh_from_worker(None))
        self.assertEqual(published[-1], inventory)
        self.assertEqual(service.snapshot.inventory, inventory)


if __name__ == '__main__':
    unittest.main()
