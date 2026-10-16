"""P 启动失败分类回归：全部远端交互使用 mock，仅诊断写入临时目录。"""

import tempfile
import unittest
from pathlib import Path, PurePosixPath
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.capture_services.openwrt import pmkid_capture as pmkid


KNOWN_LOG = (
    "hcxdumptool 6.2.4\nfailed to detect wlan interface\n"
    "failed to restore old flags: No such device"
)


class PmkidStartupTests(unittest.TestCase):
    """验证错误分类优先于接口恢复，且保留原有诊断与取消语义。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = SimpleNamespace(
            local_dir=Path(self.temp.name), remote_dir=PurePosixPath('/mock/session')
        )
        self.diag = self.workspace.local_dir / 'hcxdumptool-wireless-diag.txt'
        self.runner = Mock()
        self.runner.run.return_value = SimpleNamespace(
            stdout='mock-interface: state DOWN', stderr='', exit_code=0, cancelled=False
        )
        self.process = Mock()
        self.process.is_running.return_value = False
        self.process.early_exit_detail.return_value = KNOWN_LOG
        self.capture = pmkid.OpenWrtPmkidCapture(self.runner, self.process)
        from modules.capture_services.test_hcx_capabilities import response
        with patch.object(self.runner, "run", return_value=response()):
            plan = self.capture.prepare("2.4G", False, (), session_id="mock-session")
        self.capture.prepare = Mock(return_value=plan)
        self.manager = Mock()
        self.recover = Mock(return_value=(True, 'recovered'))
        self.cancel = Event()

    def probe(self):
        """调用真实启动编排，恢复回调只记录调用次数。"""
        self.capture._probe_startup(
            'mock-interface', 'mock-session', self.workspace, self.manager,
            self.cancel, recover_monitor=self.recover,
        )

    def test_known_failure_down_single_probe_preserves_diagnostics(self):
        def stopped(*_args):
            self.assertIn(KNOWN_LOG, self.diag.read_text(encoding='utf-8'))

        self.process.stop.side_effect = stopped
        with patch.object(pmkid, 'read_monitor_status', return_value='down') as status:
            with patch.object(self.capture, '_verify_monitor'):
                with self.assertRaises(RuntimeError) as caught:
                    self.capture.capture(
                        self.workspace, 'mock-interface', 'mock-session', 5, (),
                        self.manager, self.cancel, recover_monitor=self.recover,
                    )
        self.process.start.assert_called_once()
        self.process.stop.assert_called_once()
        self.recover.assert_not_called()
        status.assert_not_called()
        message = str(caught.exception)
        self.assertNotIn(KNOWN_LOG, message)
        self.assertNotIn('WEXT', message)
        self.assertIn('PMKID', message)
        self.assertEqual(caught.exception.diagnostic_detail, KNOWN_LOG)
        saved = self.diag.read_text(encoding='utf-8')
        self.assertIn('===== tool-log =====\n' + KNOWN_LOG, saved)
        self.assertIn('state DOWN', saved)

    def test_plain_message_export_keeps_original_tool_diagnostic(self):
        import zipfile
        from modules.log_services import DiagnosticReference, export_logs
        with self.assertRaises(RuntimeError) as caught:
            self.probe()
        output = self.workspace.local_dir / "diagnostics.zip"
        reference = DiagnosticReference(self.diag, self.workspace.local_dir)
        result = export_logs(output, "PMKID", [(str(caught.exception), "error")],
                             references=((reference, 1),))
        self.assertEqual(result["diagnostics_included"], 1)
        with zipfile.ZipFile(output) as archive:
            self.assertNotIn(KNOWN_LOG, archive.read("information.txt").decode("utf-8"))
            saved = archive.read("diagnostics/diagnostic-001.txt").decode("utf-8")
            self.assertIn(KNOWN_LOG, saved)

    def test_static_mode_rejected_before_backend_preparation(self):
        from modules.capture_services.backends.openwrt_backend import OpenWrtCaptureBackend
        from modules.capture_services.openwrt.hcx_capabilities import HcxCompatibilityError
        backend = OpenWrtCaptureBackend()
        backend.ssh_client = SimpleNamespace(connected=True)
        backend.pmkid_capture = Mock()
        backend.radio_session = Mock()
        settings = {"mode": "global", "pmkid_active_beacon": True,
                    "resolved_output_dir": str(self.workspace.local_dir)}
        with self.assertRaises(HcxCompatibilityError):
            backend.capture_pmkid("mock-session", settings, ())
        self.assertTrue(settings["pmkid_active_beacon"])
        backend.pmkid_capture.prepare.assert_not_called()
        backend.radio_session.create.assert_not_called()

    def test_page_rejects_mode_before_takeover_confirmation(self):
        from modules.main_pages.packet_capture_page import PacketCapturePage
        page = SimpleNamespace(
            capture_service=Mock(), openwrt_tab=Mock(), info_panel=Mock(),
            _require_feature_dependencies=Mock(return_value=False),
            _pmkid_takeover_need=Mock(), _blocked_by_same_band=Mock())
        page.capture_service.openwrt_snapshot.connection_state.value = "connected"
        page.openwrt_tab.connection_settings.return_value = {
            "mode": "global", "pmkid_active_beacon": True}
        with patch("modules.main_pages.packet_capture_page.MessageDialog") as dialog:
            PacketCapturePage._start_openwrt_pmkid(page)
        dialog.return_value.exec.assert_called_once()
        page._pmkid_takeover_need.assert_not_called()
        page.capture_service.capture_openwrt_pmkid_async.assert_not_called()

    def test_unrelated_missing_interface_keeps_one_recovery(self):
        self.process.early_exit_detail.return_value = 'No such device'
        with patch.object(pmkid, 'read_monitor_status', return_value='missing') as status:
            with self.assertRaises(RuntimeError) as caught:
                self.probe()
        self.assertEqual(self.process.start.call_count, 2)
        self.assertEqual(self.process.stop.call_count, 2)
        self.recover.assert_called_once()
        status.assert_called_once()
        self.assertNotIn('WEXT', str(caught.exception))
        self.assertNotIn('兼容性问题', str(caught.exception))
        self.assertIn('No such device', self.diag.read_text(encoding='utf-8'))

    def test_generic_failure_does_not_attribute_router_compatibility(self):
        for detail in ('unrecognized option', 'failed to restore old flags: No such device', ''):
            with self.subTest(detail=detail):
                self.process.early_exit_detail.return_value = detail
                with patch.object(pmkid, 'read_monitor_status', return_value='up'):
                    with self.assertRaises(RuntimeError) as caught:
                        self.probe()
                self.assertIs(type(caught.exception), RuntimeError)
                self.assertNotIn('兼容性问题', str(caught.exception))
                self.assertNotIn('WEXT', str(caught.exception))
                self.assertEqual(caught.exception.diagnostic_detail, detail or 'No remote tool log')
        self.recover.assert_not_called()

    def test_failure_message_chain_preserves_attribution_and_cancellation(self):
        from modules.capture_services.backends.openwrt_backend import _fail_with_site, _ssh_lost_error
        from modules.capture_services.capture_service import CaptureService
        from modules.capture_services.openwrt.models import OpenWrtSessionSnapshot
        from modules.capture_services.task_worker import CaptureTaskWorker

        service = SimpleNamespace(
            openwrt_backend=SimpleNamespace(
                ssh_client=SimpleNamespace(connected=True),
                snapshot=OpenWrtSessionSnapshot.initial(),
            ),
            openwrtSnapshotChanged=Mock(), messageGenerated=Mock(), task_controller=Mock(),
        )
        service._task_failure_snapshot = lambda summary: CaptureService._task_failure_snapshot(service, summary)

        def operation(_event):
            try:
                self.probe()
            except RuntimeError as exc:
                raise _fail_with_site(_ssh_lost_error(service.openwrt_backend.ssh_client, exc), self.workspace)

        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                if cancelled:
                    self.cancel.set()
                worker = CaptureTaskWorker(operation, self.cancel)
                worker.failed.connect(lambda summary, detail: CaptureService._on_openwrt_pmkid_failed(service, summary, detail))
                worker.run()
                message, level = service.messageGenerated.emit.call_args.args
                self.assertIn(str(self.workspace.local_dir), message)
                self.assertIn(service.openwrt_backend.snapshot.last_error, message)
                self.assertEqual(level, 'info' if cancelled else 'error')
                service.task_controller.finish.assert_called_with(failed=not cancelled)
                if cancelled:
                    self.assertIn('已取消', message)
                    self.assertNotIn('兼容性问题', message)
                else:
                    self.assertIn('PMKID', message)
                    self.assertNotIn(KNOWN_LOG, message)

    def test_installed_dependency_tooltip_does_not_claim_compatibility(self):
        from modules.capture_services.openwrt.dependency_manager import OpenWrtDependencyManager
        from modules.main_pages.packet_capture.openwrt.dependency_section import DependencySection

        manager = OpenWrtDependencyManager(self.runner)
        for state, version in (('ready', '6.2.4'), ('ready', '版本未知'), ('missing', '')):
            with self.subTest(state=state, version=version):
                with patch.object(manager, '_probe_command', return_value=(state, version)):
                    dependencies = manager.check({'pmkid': True}, True)
                item = next(item for item in dependencies if item.key == 'pmkid')
                self.assertEqual(item.state.value, state)
                if state == 'ready':
                    self.assertIn(version, item.detail)
                    self.assertIn('不代表 hcxdumptool', item.detail)
                else:
                    self.assertNotIn('已安装', item.detail)
                section = SimpleNamespace(
                    statuses={'pmkid': Mock()}, install_button=Mock(), uninstall_button=Mock(),
                    _sync_task_button=Mock(),
                )
                DependencySection.apply_snapshot(section, SimpleNamespace(
                    dependencies=dependencies, connection_state=SimpleNamespace(value='connected'),
                    task_state='idle', task_type=None,
                ))
                section.statuses['pmkid'].setToolTip.assert_called_once_with(item.detail)
                section.statuses['pmkid'].setText.assert_called_once_with('已安装' if state == 'ready' else '缺少依赖')

    def test_diagnostic_failure_does_not_enable_retry(self):
        for result in ('', OSError('mock disk failure')):
            with self.subTest(result=result):
                options = ({'side_effect': result} if isinstance(result, Exception)
                           else {'return_value': result})
                with patch.object(pmkid, 'collect_tool_failure_diagnostics', **options):
                    with self.assertRaises(RuntimeError) as caught:
                        self.probe()
                self.assertEqual(caught.exception.diagnostic_detail, KNOWN_LOG)
                self.assertNotIn('无线诊断已一并保留', str(caught.exception))
        self.assertEqual(self.process.start.call_count, 2)
        self.recover.assert_not_called()

    def test_cancel_skips_diagnostics_and_recovery_but_stops_probe(self):
        # Cancel once the process exists; pre-start cancellation must start nothing.
        self.process.start.side_effect = lambda *args, **kwargs: (self.cancel.set(), Mock())[1]
        with self.assertRaisesRegex(RuntimeError, '已取消'):
            self.probe()
        self.process.stop.assert_called_once()
        self.runner.run.assert_not_called()
        self.recover.assert_not_called()
        self.assertFalse(self.diag.exists())

    def test_success_skips_diagnostics_and_recovery(self):
        self.process.is_running.return_value = True
        with patch.object(pmkid.time, 'monotonic', side_effect=[0, 0, 7]):
            with patch.object(pmkid.time, 'sleep'):
                self.probe()
        self.process.start.assert_called_once()
        self.process.stop.assert_called_once()
        self.runner.run.assert_not_called()
        self.recover.assert_not_called()
        self.assertFalse(self.diag.exists())


if __name__ == '__main__':
    unittest.main()
