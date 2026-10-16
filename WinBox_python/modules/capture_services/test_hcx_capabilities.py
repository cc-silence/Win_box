"""工具适配定向回归；所有远端边界 mock，不运行无线工具。"""

import shlex
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.capture_services.openwrt.command_runner import RemoteCommandResult
from modules.capture_services.openwrt.hcx_capabilities import (
    HcxCompatibilityError, hcx_capture_command, read_hcx_capabilities,
)
from modules.capture_services.openwrt.pmkid_capture import OpenWrtPmkidCapture


# 摘取官方标签 usage 的参数声明，不把参考脚本的版本注释当 API 证据。
HELP_624 = """hcxdumptool 6.2.4 (C) 2021 ZeroBeat
-i <interface> : interface
-o <dump file> : output file in pcapng format
-s <digit>     : set predefined scanlist
--silent                           : do not transmit!
--enable_status=<digit>            : enable real-time display
--active_beacon                    : transmit beacon from collected ESSIDs
--filtermode=<digit>               : user space filter mode
--filterlist_ap=<file or MAC>      : ACCESS POINT MAC or MAC filter list
--bpfc=<file>                     : input kernel BPF code
"""
HELP_635 = """hcxdumptool 6.3.5  (C) 2024 ZeroBeat
-i <INTERFACE> : name of INTERFACE to be used
-w <outfile>   : write packets to a pcapng-format file
-c <digit>     : set channel (1a,2a,36b,...)
--attemptapmax=<digit>    : set maximum of received BEACONs
--attemptclientmax=<digit>: set maximum of attempts to request an EAPOL M2
--disable_beacon          : disable internal BEACON
--disable_deauthentication : do not disconnect
--disable_proberequest : do not send probe requests
--disable_reassociation : do not reassociate existing clients
--bpf=<file>               : input BPF code
"""


HELP_634 = HELP_635.replace("6.3.5", "6.3.4")

def response(text=HELP_624, **kwargs):
    """构造真实结果模型，不使用 Mock 的隐式真值充当命令成功。"""

    return RemoteCommandResult("hcxdumptool_capabilities", stdout=text, **{"exit_code": 0, **kwargs})


class HcxCapabilityTests(unittest.TestCase):
    def setUp(self):
        self.runner = Mock()
        self.runner.run.return_value = response()
        self.event = Event()

    def test_old_output_and_passive_flags_match_band(self):
        for band in ("2.4G", "5G"):
            with self.subTest(band=band):
                capabilities = read_hcx_capabilities(self.runner, self.event)
                args = shlex.split(hcx_capture_command("mock interface", "/mock/output file", capabilities.capture_options(band, bpf_path="/mock/filter")))
                self.assertEqual(args[:5], ["hcxdumptool", "-i", "mock interface", "-o", "/mock/output file"])
                self.assertEqual(args[5:], ["-s", "2" if band == "2.4G" else "3", "--silent", "--enable_status=15", "--bpfc=/mock/filter"])

    def test_new_passivity_requires_bpf_and_all_disable_flags(self):
        self.runner.run.return_value = response(HELP_635)
        capability = read_hcx_capabilities(self.runner)
        self.assertIn("-w", capability.options)
        self.assertNotIn("-o", capability.options)
        for band in ("2.4G", "5G"):
            with self.assertRaisesRegex(HcxCompatibilityError, "BPF"):
                capability.capture_options(band)
            options = capability.capture_options(band, bpf_path="/mock/capture.bpf")
            self.assertEqual(options[0], "-w")
            self.assertIn("--attemptapmax=0", options)
            self.assertIn("--attemptclientmax=0", options)
            self.assertIn("--disable_beacon", options)
            self.assertNotIn("-A", options)
            self.assertNotIn("-F", options)
            self.assertTrue(all(value.endswith("a" if band == "2.4G" else "b") for value in options[2].split(",")))

    def test_unknown_versions_are_not_inferred_from_similar_api(self):
        for version in ("6.3.0", "6.3.6", "7.0.0"):
            self.runner.run.return_value = response(HELP_635.replace("6.3.5", version))
            capability = read_hcx_capabilities(self.runner)
            with self.assertRaisesRegex(HcxCompatibilityError, version):
                capability.capture_options("2.4G")

    def test_malformed_or_conflicting_identity_refused(self):
        for text in ("", "libc 6.2.4", HELP_624.replace("6.2.4", "6.2.4-dev"), HELP_624 + HELP_635):
            self.runner.run.return_value = response(text)
            with self.assertRaises(HcxCompatibilityError):
                read_hcx_capabilities(self.runner)

    def test_option_mentions_in_prose_do_not_prove_capabilities(self):
        self.runner.run.return_value = response(HELP_624.replace("--silent ", "use --silent "))
        with self.assertRaisesRegex(HcxCompatibilityError, "--silent"):
            read_hcx_capabilities(self.runner).capture_options("2.4G", bpf_path="/mock/filter")

    def test_each_required_option_is_enforced(self):
        for text, required in (
            (HELP_624, {"-i", "-o", "-s", "--silent", "--enable_status", "--bpfc"}),
            (HELP_635, {"-i", "-w", "-c", "--attemptapmax", "--attemptclientmax", "--disable_beacon", "--bpf"}),
        ):
            self.runner.run.return_value = response(text)
            capabilities = read_hcx_capabilities(self.runner)
            for option in required:
                with self.subTest(version=capabilities.version, option=option), self.assertRaises(HcxCompatibilityError):
                    replace(capabilities, options=capabilities.options - {option}).capture_options("2.4G", bpf_path="/mock/filter")

    def test_exact_version_mode_matrix(self):
        for text in (HELP_624, HELP_634, HELP_635):
            self.runner.run.return_value = response(text)
            capabilities = read_hcx_capabilities(self.runner)
            for active, filtered in ((False, False), (True, False), (False, True), (True, True)):
                with self.subTest(version=capabilities.version, active=active, filtered=filtered):
                    if active and (not filtered or text != HELP_634):
                        with self.assertRaises(HcxCompatibilityError):
                            capabilities.capture_options("2.4G", active, filtered, "/mock/filter")
                    else:
                        args = capabilities.capture_options("2.4G", active, filtered, "/mock/filter")
                        if active:
                            self.assertIn("--attemptapmax=3", args)
                            self.assertIn("--attemptclientmax=0", args)
                            self.assertIn("--disable_deauthentication", args)
                            self.assertIn("--disable_reassociation", args)
                            self.assertIn("--disable_beacon", args)
                            self.assertNotIn("--disable_association", args)
                        if filtered:
                            self.assertTrue(any(arg.endswith("=/mock/filter") for arg in args))

    def test_failure_timeout_and_transport_exception_do_not_retry(self):
        for result in (response(exit_code=1), response(timed_out=True), OSError("transport failed")):
            runner = Mock()
            if isinstance(result, Exception):
                runner.run.side_effect = result
            else:
                runner.run.return_value = result
            with self.assertRaises((RuntimeError, OSError)):
                read_hcx_capabilities(runner, self.event)
            runner.run.assert_called_once_with("hcxdumptool_capabilities", "hcxdumptool -h", timeout=10, cancel_event=self.event)

    def test_cancellation_before_during_and_after_read(self):
        self.event.set()
        with self.assertRaisesRegex(RuntimeError, "已取消"):
            read_hcx_capabilities(self.runner, self.event)
        self.runner.run.assert_not_called()
        self.event.clear()
        self.runner.run.return_value = response(cancelled=True)
        with self.assertRaisesRegex(RuntimeError, "已取消"):
            read_hcx_capabilities(self.runner, self.event)
        self.runner.run.side_effect = lambda *a, **kw: (self.event.set(), response())[1]
        with self.assertRaisesRegex(RuntimeError, "已取消"):
            read_hcx_capabilities(self.runner, self.event)

    def test_dependency_probe_uses_same_single_query_and_propagates_cancel(self):
        from modules.capture_services.openwrt.dependency_manager import OpenWrtDependencyManager
        manager = OpenWrtDependencyManager(self.runner)
        self.assertEqual(manager._probe_version("hcxdumptool", self.event), "6.2.4")
        self.runner.run.assert_called_once()
        self.event.set()
        with self.assertRaisesRegex(RuntimeError, "已取消"):
            manager._probe_version("hcxdumptool", self.event)

    def test_saved_feature_and_active_switches_are_not_changed_by_adaptation(self):
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        with tempfile.TemporaryDirectory() as directory:
            manager = CaptureSettingsManager(Path(directory) / "settings.json")
            for active in (False, True):
                for enabled in (False, True):
                    manager.save({"openwrt": {"pmkid_active_beacon": active,
                        "enabled_features": {"pmkid": enabled}, "mode": "filter"}})
                    options = manager.load()["openwrt"]
                    self.assertIs(options["pmkid_active_beacon"], active)
                    self.assertIs(options["enabled_features"]["pmkid"], enabled)
                    self.assertEqual(options["mode"], "filter")
                    capture = OpenWrtPmkidCapture(self.runner, Mock())
                    if active:
                        with self.assertRaises(HcxCompatibilityError):
                            capture.prepare("2.4G", active, ("02:00:00:00:00:01",))
                    else:
                        self.assertTrue(capture.prepare("2.4G", active, ("02:00:00:00:00:01",)).bpf_text)
                    self.assertEqual(manager.load()["openwrt"], options)

    def test_disabled_dependency_feature_does_not_probe_tool(self):
        from modules.capture_services.openwrt.dependency_manager import OpenWrtDependencyManager
        result = OpenWrtDependencyManager(self.runner).check({"pmkid": False}, True, self.event)
        self.assertEqual(next(item for item in result if item.key == "pmkid").state.value, "disabled")
        self.runner.run.assert_not_called()


class HcxExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = SimpleNamespace(local_dir=Path(self.temp.name), remote_dir="/mock/session")
        self.runner = Mock()
        self.runner.run.return_value = response()
        self.process = Mock()
        self.process.is_running.return_value = True
        self.capture = OpenWrtPmkidCapture(self.runner, self.process)
        self.capture._verify_monitor = Mock()
        monitor = patch("modules.capture_services.openwrt.pmkid_capture.read_monitor_status", return_value="ready")
        monitor.start()
        self.addCleanup(monitor.stop)
        self.manager = Mock()
        self.event = Event()
        self.now = 0
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.advance)
        patcher = patch("modules.capture_services.openwrt.pmkid_capture.time", clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_isolated_tool_used_by_probe_and_capture(self):
        connection=object()
        self.runner.ssh_client._client=connection
        executable='/tmp/winbox-compatible-test/hcxdumptool'
        self.capture.tool_selection=(connection,executable)
        self.run_capture()
        commands=[call.args[1] for call in self.process.start.call_args_list]
        self.assertEqual(len(commands),2)
        self.assertTrue(all(executable in command for command in commands))
        self.assertIn(executable,self.runner.run.call_args_list[0].args[1])

    def advance(self, seconds):
        self.now += seconds

    def run_capture(self, **kwargs):
        return self.capture.capture(self.workspace, "mock-interface", "session", 5, (), self.manager,
                                    self.event, idle_timeout=0, **kwargs)

    def test_probe_and_capture_share_parameters_and_next_task_redetects(self):
        for text in (HELP_624, HELP_634, HELP_635, HELP_624):
            self.runner.run.return_value = response(text)
            self.now = 0
            self.process.reset_mock()
            self.runner.reset_mock()
            result = self.run_capture(band="5G")
            self.assertTrue(result.pcapng_path.endswith("pmkid.pcapng"))
            commands = [shlex.split(call.args[1]) for call in self.process.start.call_args_list]
            self.assertEqual(len(commands), 2)
            output = "-w" if text in (HELP_634, HELP_635) else "-o"
            self.assertEqual(commands[0][3:5], [output, "/dev/null"])
            self.assertEqual(commands[1][3:5], [output, "/mock/session/pmkid.pcapng"])
            commands[0][4] = commands[1][4]
            self.assertEqual(commands[0], commands[1])
            reads = [c for c in self.runner.run.call_args_list if c.args[0] == "hcxdumptool_capabilities"]
            self.assertEqual(len(reads), 1)
            self.assertEqual(self.process.stop.call_count, 2)

    def test_rejected_direct_capture_never_starts_monitor_or_tool(self):
        for active, targets in ((True, ("02:00:00:00:00:01",)),):
            with self.assertRaises(HcxCompatibilityError):
                self.capture.capture(self.workspace, "mock", "s", 5, targets, self.manager,
                                     self.event, active_beacon=active)
        self.capture._verify_monitor.assert_not_called()
        self.process.start.assert_not_called()
        self.manager.upload_atomic.assert_not_called()

    def test_option_error_does_not_trigger_monitor_recovery(self):
        self.process.is_running.return_value = False
        self.process.early_exit_detail.return_value = "unrecognized option"
        recover = Mock(return_value=(True, "recovered"))
        with patch("modules.capture_services.openwrt.pmkid_capture.collect_tool_failure_diagnostics", return_value=""), patch(
            "modules.capture_services.openwrt.pmkid_capture.read_monitor_status", return_value="down",
        ) as status, self.assertRaisesRegex(RuntimeError, "PMKID"):
            self.run_capture(recover_monitor=recover)
        self.process.start.assert_called_once()
        self.process.stop.assert_called_once()
        recover.assert_not_called()
        status.assert_not_called()

    def test_cancel_during_probe_stops_owned_process_without_capture_or_download(self):
        self.process.is_running.side_effect = lambda *a: (self.event.set(), True)[1]
        with self.assertRaisesRegex(RuntimeError, "已取消"):
            self.run_capture()
        self.process.start.assert_called_once()
        self.process.stop.assert_called_once()
        self.manager.download_atomic.assert_not_called()

    def test_backend_rejects_before_workspace_takeover_and_monitor(self):
        from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=True)
        backend.pmkid_capture = self.capture
        backend.workspace_manager = Mock()
        backend.radio_session = Mock()
        backend._find_scan_radio = Mock()
        backend._maybe_takeover = Mock()
        for active, targets in ((True, ("02:00:00:00:00:01",)),):
            options = {"resolved_output_dir": self.temp.name, "pmkid_active_beacon": active,
                       "idle_radio_only": True, "allow_radio_takeover": True}
            original = dict(options)
            with self.assertRaises(HcxCompatibilityError):
                backend.capture_pmkid("s", options, targets, self.event)
            self.assertEqual(options, original)
        backend.workspace_manager.create.assert_not_called()
        backend.radio_session.create.assert_not_called()
        backend._find_scan_radio.assert_not_called()
        backend._maybe_takeover.assert_not_called()
        self.assertFalse(backend.is_running())

    def test_plan_rejects_changed_session_target_mode_runner_and_connection(self):
        plan = self.capture.prepare("2.4G", False, (), self.event, session_id="session")
        for change in ({"session_id": "other"}, {"band": "5G"}, {"active_beacon": True},
                       {"targets": ("02:00:00:00:00:01",)}, {"runner": Mock()}):
            values = dict(runner=self.runner, session_id="session", band="2.4G", active_beacon=False, targets=())
            values.update(change)
            with self.assertRaises(HcxCompatibilityError):
                plan.validate(**values)
        self.runner.ssh_client._client = object()
        with self.assertRaises(HcxCompatibilityError):
            self.run_capture(command_options=plan)
        self.process.start.assert_not_called()

    def test_arbitrary_command_tuple_cannot_bypass_gate(self):
        with self.assertRaises(HcxCompatibilityError):
            self.run_capture(command_options=("-o", "--active_beacon"))
        self.process.start.assert_not_called()

    def test_filter_uploaded_once_before_both_commands_and_cancel_prevents_start(self):
        targets = ("02:00:00:00:00:01",)
        for text in (HELP_624, HELP_634, HELP_635):
            self.runner.run.return_value = response(text)
            self.manager.reset_mock()
            self.process.reset_mock()
            self.capture.capture(self.workspace, "mock", "s", 5, targets, self.manager, self.event)
            self.manager.upload_atomic.assert_called_once()
            content = (self.workspace.local_dir / "capture.bpf").read_text("ascii")
            self.assertEqual(len(content.splitlines()[0].split()), 1 if text == HELP_624 else 4)
            for call in self.process.start.call_args_list:
                self.assertIn("/mock/session/capture.bpf", call.args[1])
        self.process.reset_mock()
        self.manager.upload_atomic.side_effect = lambda *a: self.event.set()
        with self.assertRaisesRegex(RuntimeError, "已取消"):
            self.capture.capture(self.workspace, "mock", "s", 5, targets, self.manager, self.event)
        self.process.start.assert_not_called()

    def test_bpf_and_argument_errors_do_not_recover_monitor(self):
        for detail in ("failed to read BPF", "invalid argument", "filter rejected"):
            self.process.reset_mock()
            self.process.is_running.return_value = False
            self.process.early_exit_detail.return_value = detail
            recover = Mock()
            with patch("modules.capture_services.openwrt.pmkid_capture.collect_tool_failure_diagnostics", return_value=""), self.assertRaises(RuntimeError):
                self.run_capture(recover_monitor=recover)
            recover.assert_not_called()
            self.process.start.assert_called_once()

    def test_probe_stop_failure_preserves_primary_diagnostic_and_never_retries(self):
        self.process.is_running.return_value = False
        self.process.early_exit_detail.return_value = "primary diagnostic"
        self.process.stop.side_effect = RuntimeError("stop failed")
        recover = Mock()
        with patch("modules.capture_services.openwrt.pmkid_capture.collect_tool_failure_diagnostics", return_value=""), self.assertRaises(RuntimeError) as caught:
            self.run_capture(recover_monitor=recover)
        self.assertIn("PMKID", str(caught.exception))
        self.assertEqual(caught.exception.primary_error.diagnostic_detail, "primary diagnostic")
        self.assertIn("stop failed", str(caught.exception))
        recover.assert_not_called()

    def test_invalid_targets_and_empty_filter_refused_before_resources(self):
        from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=True)
        backend.pmkid_capture = self.capture
        backend._find_scan_radio = Mock()
        for targets in ((), ("FF:FF:FF:FF:FF:FF",), ("00:00:00:00:00:00",), ("bad;command",)):
            with self.assertRaises(ValueError):
                backend.capture_pmkid("s", {"mode": "filter", "resolved_output_dir": self.temp.name}, targets)
        backend._find_scan_radio.assert_not_called()
        self.runner.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
