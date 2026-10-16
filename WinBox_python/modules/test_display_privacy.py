import os
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QWidget
from modules.display_privacy import DisplayPrivacy, masker_for
from modules.main_pages.info_panel import InfoPanel
from modules.log_services import export_logs, DiagnosticReference, MAX_INFO_BYTES
APP = QApplication.instance() or QApplication([])

class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.owner = QWidget()
        self.owner.display_privacy = DisplayPrivacy(self.owner)
        self.owner.display_privacy.register_values(['LabNetwork', 'LabNetwork.cap'])
        self.panel = InfoPanel(self.owner, floating_zoom_controls=True)
    def tearDown(self):
        self.owner.deleteLater()
        APP.sendPostedEvents()
    def test_projection_restores_history_and_local_choice(self):
        raw = 'LabNetwork 12:34:56:78:9a:bc LabNetwork.cap'
        self.panel.append_info(raw, 'warning')
        self.assertEqual(self.panel.info_box.toPlainText(), raw)
        self.owner.display_privacy.set_enabled(True)
        self.assertNotIn('LabNetwork', self.panel.info_box.toPlainText())
        self.assertNotIn('12:34', self.panel.info_box.toPlainText())
        self.assertEqual(self.panel.export_entries()[0], (raw, 'warning'))
        self.panel.set_content_hidden(True)
        self.owner.display_privacy.set_enabled(False)
        self.assertTrue(self.panel._content_hidden)
        self.assertEqual(self.panel.info_box.toPlainText(), raw)
        self.panel.set_local_masker(masker_for(['LabNetwork'], mask_mac=False))
        self.assertNotIn('LabNetwork', self.panel.info_box.toPlainText())
        self.assertIn('12:34', self.panel.info_box.toPlainText())
    def test_unchanged_mask_does_not_rebuild_log_document_and_overflow_is_bounded(self):
        mask = masker_for(['LabNetwork'], mask_mac=False)
        self.panel.set_local_masker(mask)
        with patch.object(self.panel, '_refresh_privacy', wraps=self.panel._refresh_privacy) as render:
            for _ in range(20):
                self.panel.set_local_masker(masker_for(['LabNetwork'], mask_mac=False))
            render.assert_not_called()
        controller = DisplayPrivacy()
        controller.MAX_IDENTITIES = 1
        controller.register_values(['one', 'two'])
        self.assertTrue(controller._overflow)
        self.assertFalse(controller._values)
        self.assertEqual(controller.masked_text('anything'), '\u2022' * 6)
        self.assertEqual(controller.text('raw'), 'raw')

    def test_clear_and_limits(self):
        self.panel.append_info('\n'.join(str(n) for n in range(2100)))
        self.assertEqual(len(self.panel.export_entries()), 2000)
        self.assertEqual(self.panel.export_entries()[0][0], '100')
        self.panel.append_info('x' * (MAX_INFO_BYTES + 100))
        self.assertLessEqual(self.panel._entry_bytes, MAX_INFO_BYTES)
        self.panel.clear()
        self.assertFalse(self.panel.export_entries())
    def test_zip_always_redacted_dedup_missing_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = ('LabNetwork 12:34:56:78:9a:bc\npassword=badsecret\n'
                   'Authorization: Bearer fakeBearerToken\nproxy=socks5://user:fakeProxySecret@host\n'
                   '-----BEGIN OPENSSH PRIVATE KEY-----\nfakePrivateBody\n-----END OPENSSH PRIVATE KEY-----\n')
            for name in ('log.txt', 'other.txt'):
                (root / name).write_text(raw, encoding='utf-8')
            (root / 'capture.cap').write_bytes(b'raw')
            result = export_logs(root / 'result.zip', 'test', [(raw, 'info')],
                self.owner.display_privacy.snapshot(),
                [(DiagnosticReference(root / n, root), 1) for n in ('log.txt', 'other.txt', 'capture.cap', 'missing.txt')])
            self.assertEqual(result['diagnostics_included'], 1)
            self.assertEqual(len(result['skipped']), 2)
            with zipfile.ZipFile(root / 'result.zip') as archive:
                for name in archive.namelist():
                    content = archive.read(name).decode('utf-8')
                    for secret in ('LabNetwork', 'badsecret', '12:34:56', 'fakeBearerToken', 'fakeProxySecret', 'fakePrivateBody'):
                        self.assertNotIn(secret, content)
                self.assertEqual(json.loads(archive.read('diagnostic-index.json'))['attachments'][0]['references'], 2)
    def test_cancel_atomic_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / 'result.zip'
            destination.write_bytes(b'original')
            cancel = threading.Event(); cancel.set()
            with self.assertRaises(InterruptedError):
                export_logs(destination, 'test', [], cancel=cancel)
            with patch('modules.log_services.os.replace', side_effect=OSError('disk failure')):
                with self.assertRaises(OSError):
                    export_logs(destination, 'test', [])
            self.assertEqual(destination.read_bytes(), b'original')
            self.assertFalse(list(Path(tmp).glob('*.part')))

class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.owner = QWidget()
        self.owner.display_privacy = DisplayPrivacy(self.owner)
    def tearDown(self):
        self.owner.deleteLater()
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_table_global_preserves_selection_sort_and_local(self):
        from PySide6.QtCore import Qt
        from modules.main_pages.packet_capture.openwrt.access_point_table import AccessPointTable
        from modules.capture_services.openwrt.models import AccessPointInfo
        self.owner.display_privacy.set_enabled(True)
        table = AccessPointTable(self.owner)
        self.assertTrue(table._privacy_header.is_masked(table.SSID_COLUMN))
        self.assertTrue(table._privacy_header.is_masked(table.BSSID_COLUMN))
        self.owner.display_privacy.set_enabled(False)
        points = (AccessPointInfo('12:34:56:78:9a:bc', 'LabNetwork', channel=1, encryption='WPA2', selected=True),
                  AccessPointInfo('22:34:56:78:9a:bc', 'OtherNetwork', channel=6, encryption='WPA2'))
        table.set_access_points(points)
        table.sortItems(7, Qt.DescendingOrder)
        before = [(table.item(r, 1).data(Qt.UserRole), table.item(r, 1).checkState()) for r in range(table.rowCount())]
        table.set_masked(mask_ssid=True)
        self.owner.display_privacy.set_enabled(True)
        self.assertTrue(all(':' not in table.item(r, 2).text() for r in range(table.rowCount())))
        table._on_eye_clicked(table.SSID_COLUMN)
        self.owner.display_privacy.set_enabled(False)
        self.assertTrue(table.mask_state()['mask_ssid_column'])
        self.assertTrue(all(table.item(r, 3).text() != 'LabNetwork' for r in range(table.rowCount())))
        after = [(table.item(r, 1).data(Qt.UserRole), table.item(r, 1).checkState()) for r in range(table.rowCount())]
        self.assertEqual(before, after)
        table.set_masked(mask_ssid=False)
        self.assertIn('LabNetwork', [table.item(r, 3).text() for r in range(table.rowCount())])
        self.assertEqual(table._points, points)

    def test_progress_titles_tooltips_and_info_follow_global(self):
        from modules.main_pages.packet_capture.openwrt.task_progress import CaptureTaskProgress
        from modules.capture_services.openwrt.models import CaptureProgress
        progress = CaptureTaskProgress(self.owner)
        self.owner.display_privacy.register_values(['LabNetwork'])
        progress.apply_progress(CaptureProgress('LabNetwork', 1, 3, 'LabNetwork details', False), 'capturing')
        self.owner.display_privacy.set_enabled(True)
        self.assertNotIn('LabNetwork', progress.title_label.text())
        self.assertNotIn('LabNetwork', progress.progress_bar.toolTip())
        self.owner.display_privacy.set_enabled(False)
        self.assertEqual(progress.title_label.text(), 'LabNetwork')
        self.assertEqual(progress.progress_bar.toolTip(), 'LabNetwork details')

    def test_signal_page_toggle_does_not_rebuild_or_change_rows(self):
        from PySide6.QtCore import QObject, Signal
        from modules.capture_services.openwrt.signal_models import RouterSignal, SignalInventory, SignalSnapshot
        from modules.main_pages.packet_capture.openwrt.router_signal_page import RouterSignalPage
        class Service(QObject):
            snapshotChanged = Signal(object)
            reconnectRequired = Signal(str)
            messageGenerated = Signal(str, str)
            dependencies_missing = False
            active = False
            messages = ()
        service = Service()
        row = RouterSignal('section', 'LabNetwork', 'ap', 'radio', '2g', False, False, 'running')
        service.snapshot = SignalSnapshot(inventory=SignalInventory((row,)), connected=True, stale=False)
        panel = InfoPanel(self.owner)
        page = RouterSignalPage(service, panel, self.owner)
        label = page._name_labels[0][0]
        self.owner.display_privacy.set_enabled(True)
        self.assertIs(page._name_labels[0][0], label)
        self.assertNotIn('LabNetwork', label.text())
        self.assertTrue(page.mask_names_check.isChecked())
        self.assertFalse(page.mask_names_check.isEnabled())
        self.owner.display_privacy.set_enabled(False)
        self.assertIn('LabNetwork', label.text())
        self.assertFalse(page.mask_names_check.isChecked())
        page.mask_names_check.setChecked(True)
        self.owner.display_privacy.set_enabled(True)
        self.owner.display_privacy.set_enabled(False)
        self.assertNotIn('LabNetwork', label.text())
        self.assertEqual(service.snapshot.inventory.rows, (row,))
        page.dispose()

    def test_theme_scale_title_and_panel_geometry(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QHBoxLayout
        from modules.ui_scale_manager import UiScaleManager
        from modules.desktop_shell.privacy_button import PrivacyTitleButton
        self.owner.ui = SimpleNamespace(rightButtons=QWidget(self.owner))
        self.owner.ui.horizontalLayout_2 = QHBoxLayout(self.owner.ui.rightButtons)
        button = PrivacyTitleButton(self.owner)
        panel = InfoPanel(self.owner, floating_zoom_controls=True)
        for light in (False, True):
            self.owner.current_theme_name = 'light.qss' if light else 'dark.qss'
            panel.set_light_theme(light)
            for scale in (100, 125, 150, 175):
                self.owner.scale_manager = UiScaleManager(scale)
                self.owner.resize(700, 400)
                self.owner.show()
                panel.resize(500, 250)
                panel.show()
                APP.processEvents()
                panel.refresh_font()
                button.refresh()
                self.assertEqual(button.button.width(), self.owner.scale_manager.px(28))
                self.assertEqual(panel.export_btn.width(), self.owner.scale_manager.px(26))
                self.assertLessEqual(panel.zoom_overlay.width(), panel.info_box.width())
                self.assertFalse(button.button.icon().isNull())
                image = panel.grab().toImage()
                self.assertFalse(image.isNull())
        button.button.click()
        self.assertTrue(self.owner.display_privacy.enabled)
        self.assertTrue(button.button.isChecked())

    def test_subscriptions_release_and_recreate(self):
        import gc
        import weakref
        from PySide6.QtCore import QCoreApplication, QEvent
        for _ in range(3):
            panel = InfoPanel(self.owner)
            ref = weakref.ref(panel)
            panel.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            del panel
            gc.collect()
            self.assertIsNone(ref())
            self.owner.display_privacy.set_enabled(not self.owner.display_privacy.enabled)
        self.assertTrue(self.owner.display_privacy.enabled)

    def test_backend_messages_retain_identity_not_password(self):
        from types import SimpleNamespace
        from modules.capture_services.openwrt.password_reporting import PasswordVerificationReporter
        from modules.capture_services.backends.openwrt_backend import _mask_name
        point = SimpleNamespace(ssid='LabNetwork', bssid='12:34:56:78:9a:bc')
        reporter = PasswordVerificationReporter([point], {'mask_ssid_column': True}, None, None)
        self.assertIn('LabNetwork', reporter.prefix(0))
        self.assertEqual(_mask_name({'mask_ssid_column': True}, point.ssid, point.bssid), 'LabNetwork')

    def test_info_panel_save_cancel_and_frozen_export(self):
        import time
        from types import SimpleNamespace
        from modules.log_services import LogExportService
        with tempfile.TemporaryDirectory() as tmp:
            service = LogExportService(self.owner)
            self.owner.runtime = SimpleNamespace(log_export_service=service, _exiting=False)
            self.owner.display_privacy.register_values(['LabNetwork'])
            panel = InfoPanel(self.owner, log_category='test')
            panel.append_info('LabNetwork before')
            with patch('PySide6.QtWidgets.QFileDialog.getSaveFileName', return_value=('', '')):
                panel._export_logs()
            self.assertFalse(service.active)
            destination = Path(tmp) / 'export.zip'
            with patch('PySide6.QtWidgets.QFileDialog.getSaveFileName', return_value=(str(destination), '')), \
                 patch('modules.common_widgets.common_dialogs.MessageDialog'):
                panel._export_logs()
                self.assertFalse(panel.export_btn.isEnabled())
                panel.clear()
                panel.append_info('after-snapshot')
                deadline = time.monotonic() + 5
                while service.active and time.monotonic() < deadline:
                    APP.processEvents(); time.sleep(.01)
            self.assertFalse(service.active)
            self.assertTrue(panel.export_btn.isEnabled())
            self.assertIsNone(panel._export_service)
            with zipfile.ZipFile(destination) as archive:
                information = archive.read('information.txt').decode('utf-8')
                self.assertNotIn('LabNetwork', information)
                self.assertIn('before', information)
                self.assertNotIn('after-snapshot', information)

    def test_runtime_is_lazy_and_privacy_survives_windows(self):
        import configparser
        from modules.desktop_shell.resident_runtime import ResidentRuntime
        config = configparser.ConfigParser()
        config['ui'] = {'theme': 'dark.qss'}
        with patch('modules.desktop_shell.resident_runtime.ConfigManager') as manager, \
             patch('modules.desktop_shell.resident_runtime.TrayController') as tray:
            manager.return_value.load.return_value = config
            tray.return_value.available = False
            runtime = ResidentRuntime(lambda: None)
            self.assertIsNone(runtime._capture_service)
            self.assertIsNone(runtime._log_export_service)
            runtime.display_privacy.set_enabled(True)
            first = QWidget(); first.display_privacy = runtime.display_privacy
            second = QWidget(); second.display_privacy = runtime.display_privacy
            panel = InfoPanel(second)
            runtime.display_privacy.register_values(['LabNetwork'])
            panel.append_info('LabNetwork')
            self.assertNotIn('LabNetwork', panel.info_box.toPlainText())
            self.assertIsNone(runtime._capture_service)
            self.assertIsNone(runtime._log_export_service)
            first.deleteLater(); second.deleteLater(); runtime.deleteLater()

class ExportBoundaryTests(unittest.TestCase):
    def test_attachment_limits_paths_and_reparse(self):
        from types import SimpleNamespace
        import stat
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); inner = root / 'session'; inner.mkdir()
            outside = root / 'outside.txt'; outside.write_text('safe')
            big = inner / 'big.log'; big.write_bytes(b'x' * (2 * 1024 * 1024 + 1))
            references = [(DiagnosticReference(inner / '..' / 'outside.txt', inner), 1),
                          (DiagnosticReference(big, inner), 1)]
            result = export_logs(root / 'result.zip', 'test', [], references=references)
            self.assertEqual(len(result['skipped']), 2)
            with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)):
                result = export_logs(root / 'reparse.zip', 'test', [], references=[(DiagnosticReference(outside, root), 1)])
            self.assertEqual(len(result['skipped']), 1)

    def test_structured_ssh_and_session_whitelist(self):
        from modules.config_manager import CAPTURE_WORK_DIR
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); session = root / ('a' * 32); session.mkdir()
            ssh = {'connected': False, 'failures': [{'stage': 'request', 'kind': 'command', 'action': 'probe',
                  'elapsed_seconds': 1.2, 'exception_type': 'TimeoutError', 'password': 'secret'}], 'password': 'secret'}
            (session / 'ssh-failure.json').write_text(json.dumps(ssh), encoding='utf-8')
            (session / 'hcx-wireless-diag.txt').write_text('ssid NeverRegistered\n.key=secret\nerror=timeout', encoding='utf-8')
            (session / 'wireless-snapshot.txt').write_text('raw secret')
            (session / 'capture.cap').write_bytes(b'raw secret')
            with patch('modules.config_manager.CAPTURE_WORK_DIR', root):
                result = export_logs(root / 'result.zip', 'test', [], references=[(DiagnosticReference(session, root, 'session'), 1)])
            self.assertEqual(result['diagnostics_included'], 2)
            with zipfile.ZipFile(root / 'result.zip') as archive:
                for name in archive.namelist():
                    self.assertNotIn('secret', archive.read(name).decode('utf-8'))
                    self.assertNotIn('NeverRegistered', archive.read(name).decode('utf-8'))
                structured = next(n for n in archive.namelist() if n.endswith('.json') and n.startswith('diagnostics/'))
                data = json.loads(archive.read(structured))
                self.assertEqual(data['failures'][0]['exception_type'], 'TimeoutError')

    def test_deadline_permissions_count_and_total_budgets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / 'one.log'; first.write_text('one')
            second = root / 'two.log'; second.write_text('two')
            refs = [(DiagnosticReference(p, root), 1) for p in (first, second)]
            with patch('modules.log_services.MAX_ATTACHMENTS', 1):
                result = export_logs(root / 'count.zip', 'test', [], references=refs)
            self.assertEqual(result['diagnostics_included'], 1)
            self.assertEqual(len(result['skipped']), 1)
            with patch('modules.log_services.MAX_TOTAL_BYTES', 1024 * 1024 + 4):
                result = export_logs(root / 'budget.zip', 'test', [], references=refs)
            self.assertEqual(result['diagnostics_included'], 1)
            self.assertEqual(len(result['skipped']), 1)
            with patch.object(Path, 'open', side_effect=PermissionError('denied')):
                result = export_logs(root / 'permissions.zip', 'test', [], references=refs)
            self.assertEqual(len(result['skipped']), 2)
            with self.assertRaises(TimeoutError):
                export_logs(root / 'deadline.zip', 'test', [], timeout=0)
            self.assertFalse((root / 'deadline.zip').exists())

    def test_async_worker_completion_and_cancel_cleanup(self):
        import time
        from PySide6.QtCore import QThread
        from modules.log_services import LogExportService
        with tempfile.TemporaryDirectory() as tmp:
            service = LogExportService()
            completed = []
            service.completed.connect(lambda result: completed.append((result, QThread.currentThread())))
            self.assertTrue(service.start(destination=Path(tmp) / 'result.zip', category='test', entries=()))
            self.assertFalse(service.start(destination=Path(tmp) / 'other.zip', category='test', entries=()))
            deadline = time.monotonic() + 5
            while service.active and time.monotonic() < deadline:
                APP.processEvents(); time.sleep(.01)
            self.assertFalse(service.active)
            self.assertEqual(len(completed), 1)
            self.assertEqual(completed[0][1], APP.thread())
            started = threading.Event()
            errors = []
            def cancellable(**arguments):
                started.set()
                arguments['cancel'].wait(3)
                raise InterruptedError('cancelled')
            service.failed.connect(errors.append)
            with patch('modules.log_services.export_logs', side_effect=cancellable):
                self.assertTrue(service.start(destination='unused', category='test', entries=()))
                self.assertTrue(started.wait(1))
                service.cancel()
                deadline = time.monotonic() + 5
                while service.active and time.monotonic() < deadline:
                    APP.processEvents(); time.sleep(.01)
            self.assertFalse(service.active)
            self.assertTrue(errors)
            service.deleteLater()

if __name__ == '__main__': unittest.main()

