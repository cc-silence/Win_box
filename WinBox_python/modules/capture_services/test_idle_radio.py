"""空闲射频策略定向回归：所有远端边界均为 mock，界面使用离屏控件。"""

import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend
from modules.capture_services.openwrt.handshake_capture import HandshakeCaptureResult
from modules.capture_services.openwrt.models import (
    AccessPointInfo, OpenWrtConnectionState, OpenWrtSessionSnapshot,
)
from modules.capture_services.openwrt.radio_policy import IdleRadioUnavailable, require_idle_phy
from modules.capture_services.openwrt.radio_session import OpenWrtRadioSession, RadioSessionRecord
from modules.config_services.capture_settings_manager import CaptureSettingsManager


BACKEND = "modules.capture_services.backends.openwrt_backend"
SESSION = "modules.capture_services.openwrt.radio_session"
PAGE = "modules.main_pages.packet_capture_page"


def response(text="idle", **values):
    """构造只读命令结果，默认成功且未取消。"""
    return SimpleNamespace(**dict(
        {"stdout": text, "stderr": "", "exit_code": 0, "cancelled": False, "timed_out": False},
        **values,
    ))


class IdlePolicyTests(unittest.TestCase):
    def setUp(self):
        self.backend = OpenWrtCaptureBackend()
        self.backend.command_runner = Mock()
        self.backend.command_runner.run.return_value = response()
        self.backend._phy_supports_band = Mock(return_value=True)
        self.backend._find_idle_sta_phy = Mock(return_value="phy0")
        self.backend._takeover_phy_for_session = Mock(return_value="owned")
        self.interfaces = {"phy0": ("sta0",), "phy1": ("ap1",)}
        self.channels = {"phy0": 0, "phy1": 6}
        self.reader = patch(BACKEND + ".read_iwdev_complete", return_value=(
            self.interfaces, self.channels, {"expected": ("phy0", "phy1")},
        ))
        self.reader.start()
        self.addCleanup(self.reader.stop)

    def test_strict_rejects_disconnected_sta_same_channel_and_monitor(self):
        for interfaces in (("sta0",), ("ap0",), ("other_monitor",)):
            with self.subTest(interfaces=interfaces):
                self.interfaces["phy0"] = interfaces
                with self.assertRaisesRegex(IdleRadioUnavailable, "没有可用的空闲射频"):
                    self.backend._find_scan_radio("2.4G", Event(), 6, True)
        self.backend._find_idle_sta_phy.assert_not_called()
        self.backend._takeover_phy_for_session.assert_not_called()

    def test_strict_accepts_verified_hardware_without_iw_instance(self):
        self.interfaces.clear()
        messages = Mock()
        phy = self.backend._find_scan_radio("5G", Event(), idle_radio_only=True, message_callback=messages)
        self.assertEqual(phy, "phy0")
        self.assertIn("phy0", messages.call_args.args[0])
        self.assertIn("已核实", messages.call_args.args[0])
        self.backend.command_runner.run.assert_called_once()

    def test_missing_instance_is_not_enough_and_unknown_is_rejected(self):
        self.interfaces.clear()
        for result in (response("busy"), response("", exit_code=1), response("idle", timed_out=True), response("partial")):
            with self.subTest(result=result):
                self.backend.command_runner.run.return_value = result
                with self.assertRaises(IdleRadioUnavailable):
                    self.backend._find_scan_radio("2.4G", Event(), idle_radio_only=True)

    def test_unsupported_free_phy_does_not_fall_back_to_business(self):
        self.interfaces["phy0"] = ()
        self.backend._phy_supports_band.return_value = False
        with self.assertRaisesRegex(IdleRadioUnavailable, "不支持 5G"):
            self.backend._find_scan_radio("5G", Event(), idle_radio_only=True)

    def test_failed_inventory_is_a_non_retryable_policy_rejection(self):
        with patch(BACKEND + ".read_iwdev_complete", side_effect=RuntimeError("read failed")):
            with self.assertRaisesRegex(IdleRadioUnavailable, "无法读取无线硬件"):
                self.backend._find_scan_radio("2.4G", Event(), idle_radio_only=True)

    def test_probe_exception_never_becomes_idle_or_exposes_raw_output(self):
        self.interfaces.clear()
        self.backend.command_runner.run.side_effect = RuntimeError("private-network-id")
        with self.assertRaises(IdleRadioUnavailable) as raised:
            self.backend._find_scan_radio("2.4G", Event(), idle_radio_only=True)
        self.assertNotIn("private-network-id", str(raised.exception))

    def test_strict_ignores_takeover_permission(self):
        for channel in (0, 6, 11):
            self.assertIsNone(self.backend._maybe_takeover(
                None, "session", "phy0", {"idle_radio_only": True, "allow_radio_takeover": True},
                Event(), target_channel=channel,
            ))
        self.backend._takeover_phy_for_session.assert_not_called()

    def test_disabled_preserves_same_channel_and_authorized_takeover(self):
        messages = Mock()
        self.assertEqual(self.backend._find_scan_radio("2.4G", Event(), 6, False, messages), "phy1")
        self.assertIn("同信道 6", messages.call_args.args[0])
        self.assertIsNone(self.backend._maybe_takeover(None, "s", "phy1", {}, Event(), target_channel=6))
        self.assertEqual(self.backend._maybe_takeover(
            None, "s", "phy1", {"allow_radio_takeover": True}, Event(),
            target_channel=11, message_callback=messages,
        ), "owned")
        self.assertIn("按本次确认临时接管", messages.call_args.args[0])
        self.backend.command_runner.run.assert_not_called()

    def test_cancelled_before_selection_never_reads_or_takes_over(self):
        event = Event()
        event.set()
        with self.assertRaisesRegex(RuntimeError, "已取消"):
            self.backend._find_scan_radio("2.4G", event, idle_radio_only=True)
        self.backend.command_runner.run.assert_not_called()
        self.backend._takeover_phy_for_session.assert_not_called()


class RadioSessionBoundaryTests(unittest.TestCase):
    def test_changed_occupancy_prevents_create_even_after_capability_probe(self):
        runner = Mock()
        runner.run.return_value = response("busy")
        session = OpenWrtRadioSession(runner)
        with patch(SESSION + ".probe_monitor_capability", return_value=(True, "")):
            with self.assertRaises(IdleRadioUnavailable):
                session.create("session", "phy0", "2.4G", Event(), idle_radio_only=True)
        self.assertIsNone(session.record)
        self.assertEqual([call.args[0] for call in runner.run.call_args_list], ["check_idle_radio"])

    def test_create_records_policy_and_cleanup_removes_only_owned_interface(self):
        runner = Mock()
        runner.run.return_value = response()
        session = OpenWrtRadioSession(runner)
        with patch(SESSION + ".probe_monitor_capability", return_value=(True, "")), patch(
            SESSION + ".read_monitor_status", return_value="ready",
        ):
            record = session.create("session", "phy0", "2.4G", Event(), idle_radio_only=True)
        self.assertTrue(record.idle_radio_only)
        self.assertEqual([call.args[0] for call in runner.run.call_args_list],
                         ["check_idle_radio", "create_monitor", "activate_monitor"])
        session.restore()
        self.assertIn(record.interface, runner.run.call_args.args[1])
        self.assertEqual(runner.run.call_args.args[0], "remove_monitor")
        self.assertIsNone(session.record)

    def test_recovery_and_heal_refuse_other_interfaces_but_keep_ownership(self):
        for status in ("missing", "down"):
            runner = Mock()
            runner.run.return_value = response("busy")
            session = OpenWrtRadioSession(runner)
            session.record = RadioSessionRecord("s", "phy0", "wbmons", "", idle_radio_only=True)
            with self.subTest(status=status), patch(SESSION + ".read_monitor_status", return_value=status):
                with self.assertRaises(IdleRadioUnavailable):
                    session.recover(Event())
            self.assertIsNotNone(session.record)
            self.assertEqual([call.args[0] for call in runner.run.call_args_list], ["check_idle_radio"])
            self.assertIn("wbmons", runner.run.call_args.args[1])

    def test_cancelled_probe_does_not_accept_idle_output(self):
        runner = Mock()
        runner.run.return_value = response(cancelled=True)
        with self.assertRaisesRegex(RuntimeError, "已取消"):
            require_idle_phy(runner, "phy0", Event())

    def test_activation_failure_rolls_back_only_owned_monitor(self):
        runner = Mock()
        runner.run.side_effect = [response(), response(), response("failed", exit_code=1), response()]
        session = OpenWrtRadioSession(runner)
        with patch(SESSION + ".probe_monitor_capability", return_value=(True, "")):
            with self.assertRaisesRegex(RuntimeError, "启用 monitor 接口失败"):
                session.create("session", "phy0", "2.4G", Event(), idle_radio_only=True)
        self.assertIsNone(session.record)
        self.assertEqual(runner.run.call_args.args[0], "remove_monitor")
        self.assertIsNone(runner.run.call_args.kwargs["cancel_event"])


class BackendEntryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.backend = OpenWrtCaptureBackend()
        self.backend.ssh_client = SimpleNamespace(connected=True)
        self.backend.command_runner = Mock()
        self.backend.workspace_manager = Mock()
        self.backend.radio_session = Mock()
        self.backend.radio_takeover = Mock()
        self.backend._notify_signal_changed = Mock()
        self.backend._phy_supports_band = Mock(return_value=True)
        self.backend._takeover_phy_for_session = Mock()
        self.backend.handshake_capture = Mock()
        self.backend.pmkid_capture.prepare = Mock(return_value=("-o", "--silent"))
        self.target = AccessPointInfo("02:00:00:00:00:01", ssid="private-name", channel=6)
        self.backend.handshake_capture.capture_passive.return_value = HandshakeCaptureResult(
            "", self.target.bssid, self.target.ssid, verdict="none",
        )
        self.settings = {"idle_radio_only": True, "allow_radio_takeover": True,
                         "resolved_output_dir": self.tmp.name, "handshake_rounds_infinite": True}
        self.workspace = SimpleNamespace(local_dir=Path(self.tmp.name) / "work", remote_dir="/tmp/fake")
        factory = patch(BACKEND + ".CaptureWorkspaceFactory.create", return_value=self.workspace)
        factory.start()
        self.addCleanup(factory.stop)

    def test_all_entry_points_reject_without_monitor_and_finish_cleanup(self):
        backend = self.backend
        actions = (
            lambda: backend.scan_wifi("s", self.settings, Event()),
            lambda: backend.capture_pmkid("s", self.settings, (), Event()),
            lambda: backend.capture_handshake_passive("s", self.settings, self.target, Event()),
            lambda: backend.capture_handshakes_passive("s", self.settings, (self.target,), Event()),
            lambda: backend.run_wps("s", self.settings, (self.target,), "second", Event()),
        )
        with patch(BACKEND + ".read_iwdev_complete", return_value=(
            {"phy0": ("sta0",)}, {}, {"expected": ("phy0",)},
        )):
            for index, action in enumerate(actions):
                with self.subTest(entry=index):
                    if index < 3:
                        with self.assertRaisesRegex(RuntimeError, "没有可用的空闲射频"):
                            action()
                    elif index == 3:
                        batch = action()
                        self.assertEqual(len(batch.results), 1)
                        self.assertIn("没有可用的空闲射频", batch.results[0].error)
                    else:
                        self.assertIn("没有可用的空闲射频", action()[0].note)
                    self.assertFalse(backend.is_running())
        backend.radio_session.create.assert_not_called()
        backend._takeover_phy_for_session.assert_not_called()
        backend.radio_takeover.restore.assert_not_called()
        self.assertEqual(backend.workspace_manager.cleanup_remote.call_count, 5)

    def test_strict_single_and_batch_pass_policy_and_privacy_safe_messages(self):
        backend = self.backend
        backend.command_runner.run.return_value = response()
        self.settings.update(handshake_rounds_infinite=False, handshake_rounds=1)
        messages = Mock()
        with patch(BACKEND + ".read_iwdev_complete", return_value=(
            {"phy0": ()}, {}, {"expected": ("phy0",)},
        )):
            backend.capture_handshake_passive("s", self.settings, self.target, Event(), message_callback=messages)
            backend.capture_handshakes_passive("b", self.settings, (self.target,), Event())
        self.assertEqual(backend.radio_session.create.call_count, 2)
        for call in backend.radio_session.create.call_args_list:
            self.assertTrue(call.kwargs["idle_radio_only"])
        text = messages.call_args.args[0]
        self.assertIn("phy0", text)
        self.assertNotIn(self.target.ssid, text)
        self.assertNotIn(self.target.bssid, text)
        backend._takeover_phy_for_session.assert_not_called()

    def test_scan_pmkid_wps_reach_tools_with_same_policy_and_cleanup(self):
        from modules.capture_services.openwrt.pmkid_capture import PmkidCaptureResult
        from modules.capture_services.openwrt.wps_capture import WpsTargetResult

        backend = self.backend
        backend.command_runner.run.return_value = response()
        backend.wifi_scanner = Mock()
        backend.pmkid_capture = Mock()
        backend.pmkid_capture.capture.return_value = PmkidCaptureResult("fake.pcapng")
        backend.wps_capture = Mock()
        backend.wps_capture.run_targets.return_value = (WpsTargetResult(self.target.bssid, self.target.ssid),)
        messages = Mock()
        for enabled in (True, False):
            self.settings["idle_radio_only"] = enabled
            with self.subTest(enabled=enabled), patch(BACKEND + ".read_iwdev_complete", return_value=(
                {"phy0": ()}, {}, {"expected": ("phy0",)},
            )), patch(BACKEND + ".finalize_result_file", return_value="fake.pcapng"), patch.object(
                backend, "_analyze_pmkid_result", return_value="analyzed",
            ):
                backend.scan_wifi("s", self.settings, Event(), message_callback=messages)
                self.assertEqual(backend.capture_pmkid("p", self.settings, (), Event(), message_callback=messages), "analyzed")
                backend.run_wps("w", self.settings, (self.target,), "second", Event(), message_callback=messages)
            for call in backend.radio_session.create.call_args_list[-3:]:
                self.assertIs(call.kwargs["idle_radio_only"], enabled)
        self.assertEqual(backend.wifi_scanner.scan.call_count, 2)
        self.assertEqual(backend.pmkid_capture.capture.call_count, 2)
        self.assertEqual(backend.wps_capture.run_targets.call_count, 2)
        self.assertEqual(backend.workspace_manager.cleanup_remote.call_count, 6)
        backend._takeover_phy_for_session.assert_not_called()
        self.assertTrue(any("phy0" in call.args[0] for call in messages.call_args_list))


class SettingsAndPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_save_reopen_toggle_and_service_execution_use_same_boolean(self):
        from modules.capture_services.capture_service import CaptureService
        from modules.main_pages.packet_capture.openwrt.capture_settings_page import CaptureSettingsPage

        snapshot = OpenWrtSessionSnapshot(connection_state=OpenWrtConnectionState.CONNECTED)
        with tempfile.TemporaryDirectory() as directory:
            manager = CaptureSettingsManager(Path(directory) / "settings.json")
            self.assertFalse(manager.load()["openwrt"]["idle_radio_only"])
            for value, expected in (("true", True), ("false", False), (None, False)):
                saved = manager.save({"openwrt": {"idle_radio_only": value}})
                self.assertIs(saved["openwrt"]["idle_radio_only"], expected)
                service = Mock(openwrt_snapshot=snapshot)
                with patch.object(CaptureSettingsPage, "_refresh_dictionary_count"):
                    page = CaptureSettingsPage(service, manager.load()["openwrt"])
                try:
                    self.assertIs(page.idle_radio_only.isChecked(), expected)
                    self.assertIn("未连接 STA", page.idle_radio_only.toolTip())
                    changed = Mock()
                    page.settingsChanged.connect(changed)
                    page.idle_radio_only.setChecked(not expected)
                    changed.assert_called_once()
                    settings = manager.save({"openwrt": page.collect_settings()})["openwrt"]
                    self.assertIs(manager.load()["openwrt"]["idle_radio_only"], not expected)
                    # 调用真实服务入口及其 worker operation，后端为 mock，不运行线程/网络。
                    service._shutting_down = False
                    service.task_controller.busy = False
                    service.task_controller.begin.return_value = Event()
                    service.verified_results.freeze.return_value = ({}, (), 0, "")
                    service.openwrt_backend.snapshot = snapshot
                    self.assertTrue(CaptureService.scan_openwrt_wifi_async(service, settings))
                    operation = service._start_openwrt_worker.call_args.args[1]
                    message = Mock()
                    operation(Event(), Mock(), message)
                    call = service.openwrt_backend.scan_wifi.call_args
                    self.assertIs(call.args[1]["idle_radio_only"], not expected)
                    self.assertIs(call.args[4], message)
                finally:
                    page.cancel_preview()
                    service.openwrtSnapshotChanged.disconnect(page._apply_snapshot)
                    page.deleteLater()
                    from PySide6.QtCore import QCoreApplication, QEvent
                    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_strict_page_never_asks_takeover_and_cancel_never_starts(self):
        from modules.main_pages.packet_capture_page import PacketCapturePage

        target = AccessPointInfo("02:00:00:00:00:01", channel=6, selected=True)
        snapshot = OpenWrtSessionSnapshot(
            connection_state=OpenWrtConnectionState.CONNECTED, access_points=(target,),
        )
        for kind in ("pmkid", "handshake"):
            for accepted in (False, True):
                with self.subTest(kind=kind, accepted=accepted):
                    page = SimpleNamespace(
                        capture_service=Mock(openwrt_snapshot=snapshot),
                        openwrt_tab=SimpleNamespace(connection_settings=lambda: {"idle_radio_only": True}),
                        _require_feature_dependencies=Mock(return_value=False),
                        _blocked_by_same_band=Mock(return_value=False),
                        _pmkid_takeover_need=Mock(side_effect=AssertionError("stale snapshot")),
                        _needs_radio_takeover=Mock(side_effect=AssertionError("stale snapshot")),
                        info_panel=Mock(),
                    )
                    with patch(PAGE + ".ConfirmDialog") as dialog, patch(PAGE + ".confirm_radio_takeover") as takeover:
                        dialog.Accepted = 1
                        dialog.return_value.exec.return_value = int(accepted)
                        getattr(PacketCapturePage, "_start_openwrt_" + kind)(page)
                    takeover.assert_not_called()
                    start = (page.capture_service.capture_openwrt_pmkid_async if kind == "pmkid"
                             else page.capture_service.capture_openwrt_handshakes_async)
                    self.assertEqual(start.call_count, int(accepted))
                    if accepted:
                        self.assertTrue(start.call_args.args[0]["idle_radio_only"])
                        self.assertNotIn("allow_radio_takeover", start.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
