"""基础回归：只使用本地模型及 mock，不连接设备或启动外部工具。"""

import unittest
import tempfile
from pathlib import Path
from dataclasses import replace
from threading import Event
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend
from modules.capture_services.openwrt.pmkid_capture import PmkidCaptureResult
from modules.capture_services.openwrt.models import (
    AccessPointInfo, ClientInfo, OpenWrtConnectionState, OpenWrtDeviceInfo,
    OpenWrtRadioInfo, OpenWrtSessionSnapshot,
)


BACKEND = "modules.capture_services.backends.openwrt_backend"


class PmkidResultTests(unittest.TestCase):
    def test_no_convertible_result_is_not_published(self):
        backend = OpenWrtCaptureBackend()
        for status in ("none", "partial"):
            with self.subTest(status=status), patch(
                BACKEND + ".analyze_handshake_cap",
                return_value=(SimpleNamespace(status=status), {}),
            ), patch(BACKEND + ".finalize_result_file") as publish:
                result = backend._analyze_pmkid_result(
                    PmkidCaptureResult("input.pcapng"), "input.pcapng", ".", {},
                    result_stem="fixture",
                )
                self.assertEqual(result.verdict, status)
                self.assertEqual(result.pcapng_path, "")
                self.assertEqual(result.convertible_count, 0)
                self.assertEqual(result.hc22000_files, ())
                self.assertNotIn(status, result.verdict_detail)
                publish.assert_not_called()

    def test_unknown_analysis_is_reported_as_check_failure(self):
        with patch(BACKEND + ".analyze_handshake_cap",
                   return_value=(SimpleNamespace(status="unknown"), {})):
            with self.assertRaises(RuntimeError):
                OpenWrtCaptureBackend()._analyze_pmkid_result(
                    PmkidCaptureResult("input.pcapng"), "input.pcapng", ".", {})

    def test_analysis_exception_is_not_a_no_result_success(self):
        with patch(BACKEND + ".analyze_handshake_cap", side_effect=ValueError("bad data")):
            with self.assertRaisesRegex(RuntimeError,"bad data"):
                OpenWrtCaptureBackend()._analyze_pmkid_result(
                    PmkidCaptureResult("input.pcapng"), "input.pcapng", ".", {})

    def test_valid_content_publishes_only_after_analysis(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            source=folder/"input.pcapng";source.write_bytes(b"fixture")
            destination=folder/"results"
            with patch(BACKEND+".analyze_handshake_cap",return_value=(None,{})), patch(
                BACKEND+".convertible_pairs",return_value={("AP","STA"):"pmkid"}
            ):
                result=OpenWrtCaptureBackend()._analyze_pmkid_result(
                    PmkidCaptureResult(str(source)),str(source),str(destination),{},
                    result_stem="verified",
                )
            self.assertEqual(Path(result.pcapng_path).read_bytes(),b"fixture")
            self.assertFalse(source.exists())
            self.assertEqual(result.verdict,"convertible")

    def test_convertible_result_still_completes(self):
        with patch(BACKEND + ".analyze_handshake_cap", return_value=(None, {})), patch(
            BACKEND + ".convertible_pairs", return_value={("AP", "STA"): "pmkid"}
        ):
            result = OpenWrtCaptureBackend()._analyze_pmkid_result(
                PmkidCaptureResult("input.pcapng"), "saved.pcapng", ".", {}
            )
        self.assertEqual(result.verdict, "convertible")
        self.assertEqual(result.pmkid_count, 1)


class RadioPolicyTests(unittest.TestCase):
    def setUp(self):
        self.backend = OpenWrtCaptureBackend()
        self.backend._takeover_phy_for_session = Mock(return_value="owned")
        self.backend._phy_supports_band = Mock(return_value=True)
        self.backend._phy_supports_channel = Mock(return_value=True)
        self.interfaces = {"phy0": ["ap0"], "phy1": ["ap1"]}
        self.channels = {"phy0": 1, "phy1": 6}
        self.reader = patch(
            BACKEND + ".read_iwdev_complete",
            return_value=(self.interfaces, self.channels, {"expected": ("phy0", "phy1")}),
        )
        self.reader.start()
        self.addCleanup(self.reader.stop)

    def test_probe_and_backend_agree_when_second_phy_is_same_channel(self):
        first = AccessPointInfo("02:00:00:00:00:01", channel=6)
        second = AccessPointInfo("02:00:00:00:00:02", channel=1)
        with patch(BACKEND + ".read_iwdev_complete",
                   return_value=(self.interfaces, self.channels,
                                 {"expected": ("phy0", "phy1")})) as read_mock:
            entries = self.backend.probe_handshake_takeover((first, second), {})
        # 多目标共用一次读取，结论与执行期选卡一致。
        self.assertEqual(read_mock.call_count, 1)
        self.assertEqual(entries[0].phy, "phy1")
        self.assertTrue(entries[0].need_takeover)
        self.assertEqual(entries[0].phy_channel, 6)
        self.assertEqual(entries[1].phy, "phy0")
        self.assertTrue(entries[1].need_takeover)
        self.assertEqual(self.backend._find_scan_radio("2.4G", None, first.channel), "phy1")
        # 跳频任务不使用定向目标的同信道优先级。
        self.assertEqual(self.backend._find_scan_radio("2.4G", None), "phy0")

    def test_free_phy_precedes_same_channel(self):
        self.interfaces["phy0"] = []
        self.assertEqual(self.backend._find_scan_radio("2.4G", None, 6), "phy0")

    def test_failed_takeover_never_creates_monitor_or_starts_capture(self):
        backend = self.backend
        backend.ssh_client = SimpleNamespace(connected=True)
        backend.radio_session = Mock()
        backend.handshake_capture = Mock()
        backend._restore_task_wireless = Mock(return_value=[])
        backend._takeover_phy_for_session.side_effect = RuntimeError("interfaces still present")
        target = AccessPointInfo("02:00:00:00:00:01", channel=6)
        entry, retry = backend._capture_single_handshake(
            None, "session", {"allow_radio_takeover": True}, ".", target, 0, 1, 1, Event(), None)
        self.assertEqual(entry.error_code, "preparation_failed")
        self.assertFalse(retry)
        backend.radio_session.create.assert_not_called()
        backend.handshake_capture.capture_passive.assert_not_called()

    def test_authorized_same_channel_requires_takeover(self):
        result = self.backend._maybe_takeover(
            None, "session", "phy1", {"allow_radio_takeover": True}, None,
            target_channel=6,
        )
        self.assertEqual(result, "owned")
        self.backend._takeover_phy_for_session.assert_called_once()

    def test_same_channel_without_authorization_never_takes_over(self):
        with self.assertRaises(RuntimeError):
            self.backend._maybe_takeover(None, "session", "phy1", {}, None, target_channel=6)
        self.backend._takeover_phy_for_session.assert_not_called()

    def test_batch_authorization_does_not_force_free_phy_takeover(self):
        self.interfaces["phy0"] = []
        self.assertIsNone(self.backend._maybe_takeover(
            None, "session", "phy0", {"allow_radio_takeover": True}, None,
            target_channel=6,
        ))
        self.backend._takeover_phy_for_session.assert_not_called()

    def test_cross_channel_requires_authorization_after_snapshot_changes(self):
        with self.assertRaisesRegex(RuntimeError, "\u5c1a\u672a\u6388\u6743"):
            self.backend._maybe_takeover(None, "session", "phy0", {}, None, target_channel=6)
        self.backend._takeover_phy_for_session.assert_not_called()

    def test_authorized_cross_channel_and_hopping_still_take_over(self):
        for channel in (6, 0):
            with self.subTest(channel=channel):
                self.assertEqual(self.backend._maybe_takeover(
                    None, "session", "phy0", {"allow_radio_takeover": True}, None,
                    target_channel=channel,
                ), "owned")
        self.assertEqual(self.backend._takeover_phy_for_session.call_count, 2)

    def test_single_and_batch_pass_target_channel_through_preparation(self):
        from modules.capture_services.openwrt.handshake_capture import HandshakeCaptureResult

        backend = self.backend
        backend.ssh_client = SimpleNamespace(connected=True)
        backend.workspace_manager = Mock()
        backend.radio_session = Mock()
        backend.handshake_capture = Mock()
        backend.handshake_capture.capture_passive.return_value = HandshakeCaptureResult(
            "", "02:00:00:00:00:01", "test", verdict="none"
        )
        backend._restore_task_wireless = Mock(return_value=[])
        backend._finish_capture_task = Mock()
        settings = {"resolved_output_dir": ".", "allow_radio_takeover": True, "handshake_rounds": 1}
        same = AccessPointInfo("02:00:00:00:00:01", channel=6)
        cross = AccessPointInfo("02:00:00:00:00:02", channel=11)
        with patch(BACKEND + ".Path.mkdir"), patch(BACKEND + ".CaptureWorkspaceFactory.create"):
            backend.capture_handshake_passive("single", settings, same)
            backend._takeover_phy_for_session.assert_called_once()
            batch = backend.capture_handshakes_passive("batch", settings, (cross, same))
        self.assertEqual(len(batch.results), 2)
        self.assertEqual([call.args[2] for call in backend._takeover_phy_for_session.call_args_list],
                         ["phy1", "phy0", "phy1"])
        self.assertEqual([call.args[1] for call in backend.radio_session.create.call_args_list],
                         ["phy1", "phy0", "phy1"])


class TmpPrecheckTests(unittest.TestCase):
    def setUp(self):
        self.backend = OpenWrtCaptureBackend()
        self.backend.command_runner = Mock()
        self.backend.process_manager = Mock()
        self.names = []

    def _ok(self, stdout):
        return SimpleNamespace(exit_code=0, cancelled=False, timed_out=False, stdout=stdout)

    def _run(self, name, command, timeout=0, cancel_event=None):
        self.names.append(name)
        return self.plan.pop(0)

    def test_enough_space_passes_without_cleanup(self):
        self.plan = [self._ok("50\n")]
        self.backend.command_runner.run = Mock(side_effect=self._run)
        self.backend._ensure_remote_tmp()
        self.assertEqual(self.names, ["check_remote_tmp"])
        self.backend.process_manager.reap_stale_processes.assert_not_called()

    def test_low_space_heals_then_passes(self):
        self.plan = [self._ok("3\n"), self._ok("done\n"), self._ok("50\n")]
        self.backend.command_runner.run = Mock(side_effect=self._run)
        self.backend._finished_sessions = {"deadbeef"}
        self.backend._ensure_remote_tmp()
        self.assertEqual(self.names,
                         ["check_remote_tmp", "recycle_residual_dirs", "check_remote_tmp"])
        self.backend.process_manager.reap_stale_processes.assert_called_once_with(
            None, force_sids={"deadbeef"})

    def test_still_low_refuses_with_reboot_hint(self):
        self.plan = [self._ok("3\n"), self._ok("done\n"), self._ok("2\n")]
        self.backend.command_runner.run = Mock(side_effect=self._run)
        with self.assertRaisesRegex(RuntimeError, "重启路由器"):
            self.backend._ensure_remote_tmp()

    def test_unreadable_disk_passes(self):
        self.backend.command_runner.run = Mock(side_effect=RuntimeError("gone"))
        self.backend._ensure_remote_tmp()
        self.backend.process_manager.reap_stale_processes.assert_not_called()


PAGE = "modules.main_pages.packet_capture_page"


class ActiveNoticeTests(unittest.TestCase):
    def test_same_channel_page_requires_consent_and_keeps_link_guard(self):
        from modules.capture_services.backends.openwrt_backend import TakeoverProbeEntry

        snapshot = replace(self.snapshot, device=OpenWrtDeviceInfo(radios=(
            OpenWrtRadioInfo("radio0", bands=("2.4G",), channel=1),
        )))
        for accepted in (False, True):
            page = self.page({"skip_handshake_confirmation": True}, snapshot)
            page.capture_service.probe_openwrt_takeover_async.return_value = "probe-1"
            with patch(PAGE + ".confirm_radio_takeover", return_value=(accepted, False)) as confirm, patch(
                PAGE + ".CaptureSettingsManager.normalized_output_dir", return_value="."):
                self.page_class._start_openwrt_handshake(page)
            # 第一阶段只做只读预检，不弹框、不启动。
            confirm.assert_not_called()
            page.capture_service.capture_openwrt_handshakes_async.assert_not_called()
            self.assertEqual(page._pending_takeover_probe[0], "probe-1")
            entry = TakeoverProbeEntry(
                self.target.bssid, "owned", "2.4G", 6,
                phy="phy0", phy_channel=6, busy=True, need_takeover=True)
            with patch(PAGE + ".confirm_radio_takeover", return_value=(accepted, False)) as confirm, patch(
                PAGE + ".CaptureSettingsManager.normalized_output_dir", return_value="."):
                self.page_class._on_takeover_probe_finished(page, "probe-1", (entry,), "", False)
            confirm.assert_called_once()
            start = page.capture_service.capture_openwrt_handshakes_async
            self.assertEqual(start.call_count, int(accepted))
            if accepted:
                self.assertTrue(start.call_args.args[0]["allow_radio_takeover"])
        page = self.page({"skip_handshake_confirmation": True}, snapshot)
        page._blocked_by_same_band.return_value = True
        with patch(PAGE + ".confirm_radio_takeover") as confirm:
            self.page_class._start_openwrt_handshake(page)
        confirm.assert_not_called()
        page.capture_service.probe_openwrt_takeover_async.assert_not_called()
        page.capture_service.capture_openwrt_handshakes_async.assert_not_called()

    def test_probe_result_gates_on_fresh_id_selection_and_entry(self):
        from modules.capture_services.backends.openwrt_backend import TakeoverProbeEntry

        page = self.page({"skip_handshake_confirmation": True}, self.snapshot)
        page._pending_takeover_probe = ("probe-1", {}, (self.target.bssid,))
        # 过期 probe 直接丢弃，不弹框、不启动。
        self.page_class._on_takeover_probe_finished(page, "probe-0", (), "", False)
        page.capture_service.capture_openwrt_handshakes_async.assert_not_called()
        self.assertEqual(page._pending_takeover_probe[0], "probe-1")
        # 取消只提示，不启动。
        self.page_class._on_takeover_probe_finished(page, "probe-1", (), "", True)
        self.assertIsNone(page._pending_takeover_probe)
        page.capture_service.capture_openwrt_handshakes_async.assert_not_called()
        # 选卡失败中止启动，可重试，不抛异常。
        page._pending_takeover_probe = ("probe-2", {}, (self.target.bssid,))
        bad = TakeoverProbeEntry(self.target.bssid, "owned", "2.4G", 6, error="boom")
        with patch(PAGE + ".MessageDialog"):
            self.page_class._on_takeover_probe_finished(page, "probe-2", (bad,), "", False)
        page.capture_service.capture_openwrt_handshakes_async.assert_not_called()

    def setUp(self):
        from modules.main_pages.packet_capture_page import PacketCapturePage

        self.page_class = PacketCapturePage
        self.target = AccessPointInfo("02:00:00:00:00:01", ssid="owned", channel=6, selected=True)
        self.snapshot = OpenWrtSessionSnapshot(
            connection_state=OpenWrtConnectionState.CONNECTED, access_points=(self.target,),
            device=OpenWrtDeviceInfo(radios=(OpenWrtRadioInfo(
                "radio0", bands=("2.4G",), channel=1,
            ),)),
        )

    def page(self, settings, snapshot):
        """用纯模型替代控件，调用真实页面入口并捕获确认框。"""
        namespace = SimpleNamespace(
            capture_service=Mock(openwrt_snapshot=snapshot),
            openwrt_tab=SimpleNamespace(connection_settings=lambda: dict(settings)),
            _require_feature_dependencies=Mock(return_value=False),
            _blocked_by_same_band=Mock(return_value=False),
            _pmkid_takeover_need=self.page_class._pmkid_takeover_need,
            _on_takeover_probe_finished=self.page_class._on_takeover_probe_finished,
            info_panel=Mock(),
        )
        namespace._launch_handshake_with_probe_result = MethodType(
            self.page_class._launch_handshake_with_probe_result, namespace)
        return namespace

    def test_pmkid_active_confirmation_for_free_and_taken_over_radios(self):
        for free in (False, True):
            for accepted in (False, True):
                with self.subTest(free=free, accepted=accepted):
                    snapshot = replace(self.snapshot, device=OpenWrtDeviceInfo(radios=(
                        OpenWrtRadioInfo("radio0", bands=("2.4G",), channel=1, free=free),
                    )))
                    page = self.page({"pmkid_active_beacon": True, "mode": "filter"}, snapshot)
                    with patch(PAGE + ".ConfirmDialog") as dialog, patch(
                        PAGE + ".confirm_radio_takeover", return_value=(True, False)
                    ) as takeover, patch(PAGE + ".CaptureSettingsManager.normalized_output_dir", return_value="."):
                        dialog.Accepted = 1
                        dialog.return_value.exec.return_value = int(accepted)
                        self.page_class._start_openwrt_pmkid(page)
                    dialog.assert_called_once()
                    self.assertIn("主动发射", dialog.call_args.args[1])
                    self.assertNotIn("被动 PMKID", dialog.call_args.args[1])
                    self.assertEqual(takeover.call_count, int(not free))
                    start = page.capture_service.capture_openwrt_pmkid_async
                    self.assertEqual(start.call_count, int(accepted))
                    if accepted:
                        self.assertTrue(start.call_args.args[0]["pmkid_active_beacon"])

    def test_pmkid_rejected_takeover_never_starts_or_requests_active_confirmation(self):
        page = self.page({"pmkid_active_beacon": True}, self.snapshot)
        with patch(PAGE + ".ConfirmDialog") as dialog, patch(
            PAGE + ".confirm_radio_takeover", return_value=(False, False)
        ):
            self.page_class._start_openwrt_pmkid(page)
        dialog.assert_not_called()
        page.capture_service.capture_openwrt_pmkid_async.assert_not_called()

    def test_pmkid_passive_confirmation_remains_passive(self):
        snapshot = replace(self.snapshot, device=OpenWrtDeviceInfo(radios=(
            OpenWrtRadioInfo("radio0", bands=("2.4G",), free=True),
        )))
        page = self.page({"pmkid_active_beacon": False}, snapshot)
        with patch(PAGE + ".ConfirmDialog") as dialog, patch(
            PAGE + ".CaptureSettingsManager.normalized_output_dir", return_value="."
        ):
            dialog.Accepted = 1
            dialog.return_value.exec.return_value = 1
            self.page_class._start_openwrt_pmkid(page)
        dialog.assert_called_once()
        self.assertIn("被动 PMKID", dialog.call_args.args[1])
        page.capture_service.capture_openwrt_pmkid_async.assert_called_once()

    def test_handshake_notice_covers_later_clients_and_cancel(self):
        from modules.capture_services.backends.openwrt_backend import TakeoverProbeEntry

        for clients in ((), (ClientInfo("02:00:00:00:00:03"),)):
            for accepted in (False, True):
                with self.subTest(clients=bool(clients), accepted=accepted):
                    snapshot = replace(self.snapshot, access_points=(replace(self.target, clients=clients),))
                    page = self.page({"active_deauth": True}, snapshot)
                    page.capture_service.probe_openwrt_takeover_async.return_value = "probe-9"
                    with patch(PAGE + ".ConfirmDialog") as dialog, patch(
                        PAGE + ".confirm_radio_takeover", return_value=True
                    ), patch(PAGE + ".CaptureSettingsManager.normalized_output_dir", return_value="."):
                        dialog.Accepted = 1
                        dialog.return_value.exec.return_value = int(accepted)
                        dialog.return_value.remember_checked = False
                        self.page_class._start_openwrt_handshake(page)
                        free = TakeoverProbeEntry(
                            self.target.bssid, "owned", "2.4G", 6,
                            phy="phy0", phy_channel=1, busy=False, need_takeover=False)
                        self.page_class._on_takeover_probe_finished(page, "probe-9", (free,), "", False)
                    dialog.assert_called_once()
                    text = dialog.call_args.args[1]
                    self.assertIn("后续发现", text)
                    self.assertIn("去认证帧", text)
                    self.assertNotIn("本次等同被动等待", text)
                    self.assertEqual(page.capture_service.capture_openwrt_handshakes_async.call_count,
                                     int(accepted))

    def test_service_start_messages_follow_active_setting_without_initial_clients(self):
        from modules.capture_services.capture_service import CaptureService

        for batch in (False, True):
            for active in (False, True):
                with self.subTest(batch=batch, active=active):
                    service = Mock()
                    service._shutting_down = False
                    service.task_controller.busy = False
                    service.task_controller.begin.return_value = Event()
                    service.openwrt_backend.snapshot = self.snapshot
                    service._masked_target.return_value = "owned"
                    service._set_capture_state.return_value = self.snapshot.access_points
                    start = (CaptureService.capture_openwrt_handshakes_async if batch
                             else CaptureService.capture_openwrt_handshake_async)
                    self.assertTrue(start(service, {"active_deauth": active}, (self.target.bssid,)))
                    text = service.messageGenerated.emit.call_args.args[0]
                    self.assertIn("主动断连" if active else "被动等待", text)
                    self.assertEqual("后续发现" in text, active)
                    service._start_openwrt_worker.assert_called_once()


if __name__ == "__main__":
    unittest.main()
