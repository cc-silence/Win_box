"""更新队列定向回归；离屏界面和模拟工作线程，不执行实际安装。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from copy import deepcopy
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QApplication, QFrame, QTableWidget, QPushButton

from modules.main_pages.software_update_page import SoftwareUpdatePage
from modules.main_pages.update_queue_controller import UpdateQueueController
from modules.main_pages.update_preflight_controller import UpdatePreflightController
from modules.main_pages.update_status_widget_factory import install_update_status_cell
from modules.main_pages.update_thread_runner import start_update_worker
from modules.main_pages.update_package_scan_worker import UpdatePackageScanResult


class QueuePage(SoftwareUpdatePage):
    _set_rows_status = SoftwareUpdatePage._set_rows_status
    _on_update_finished = SoftwareUpdatePage._on_update_finished
    _on_update_thread_finished = SoftwareUpdatePage._on_update_thread_finished
    has_background_activity = SoftwareUpdatePage.has_background_activity
    cancel_queued_update = SoftwareUpdatePage.cancel_queued_update

    def __init__(self):
        QFrame.__init__(self)
        self.runtime = Mock()
        self._threads, self._workers = {}, {}
        self._preflight_threads, self._preflight_workers = {}, {}
        self._active_update_id = None
        self._update_log_paths = {}
        self.rows, self.row_by_id, self.started = [], {}, []
        self._install_status_cell = Mock()
        self._append_info = Mock()
        self.info_panel = Mock()
        self.on_begin = None
        self.light_theme = False
        self.scale_manager = None
        self.software_manager = SimpleNamespace(normalize_update_config=lambda config: deepcopy(config))
        self._update_queue = UpdateQueueController(self)

    def add(self, sid):
        row = {'id': str(sid), 'name': str(sid), 'status': 'ready', 'node': {'update': {'strategy': 'extract_copy'}}}
        self.rows.extend([row, dict(row)])
        self.row_by_id[str(sid)] = row
        return row

    def _begin_queued_update(self, row):
        self.started.append(row['id'])
        if self.on_begin:
            self.on_begin(row)

    def _on_update_progress(self, *args):
        pass


class QueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.page = QueuePage()
        self.queue = self.page._update_queue
        self.addCleanup(self.page.deleteLater)

    def flush(self):
        for _ in range(5):
            self.app.processEvents()

    def tick(self):
        self.app.processEvents()
        sleep(0.005)

    def enqueue(self, count=6):
        for sid in range(count):
            self.queue.enqueue(self.page.add(sid))
        self.flush()

    def test_three_slots_include_preflight_and_refill_fifo(self):
        self.enqueue()
        self.assertEqual(self.page.started, ['0', '1', '2'])
        self.assertEqual(self.queue.status('3'), 'queued')
        self.assertTrue(all(row['status'] == 'queued' for row in self.page.rows if row['id'] == '3'))
        self.assertTrue(self.page.has_background_activity())
        self.page._set_rows_status('1', 'ready')
        self.flush()
        self.assertEqual(self.page.started, ['0', '1', '2', '3'])
        self.page._set_rows_status('0', 'failed')
        self.flush()
        self.assertEqual(self.page.started[-1], '4')
        self.assertEqual(len(self.queue._active), 3)

    def test_public_update_button_uses_the_shared_queue(self):
        self.page._fresh_software_node = Mock(return_value=None)
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / 'fixture.zip'
            package.write_bytes(b'fixture')
            for sid in range(5):
                row = self.page.add(sid)
                row['package_path'] = package
                SoftwareUpdatePage.start_update(self.page, row)
                SoftwareUpdatePage.start_update(self.page, dict(row))
            self.flush()
        self.assertEqual(self.page.started, ['0', '1', '2'])
        self.assertEqual(list(self.queue._waiting), ['3', '4'])
        self.assertEqual(self.page._fresh_software_node.call_count, 5)

    def test_duplicates_across_tabs_and_active_tasks_are_ignored(self):
        self.enqueue(4)
        self.assertFalse(self.queue.enqueue(dict(self.page.rows[-1])))
        self.assertFalse(self.queue.enqueue(dict(self.page.rows[0])))
        self.assertEqual(len(self.queue._waiting), 1)
        self.assertEqual(len(self.queue._active), 3)

    def test_cancel_waiting_never_starts_it_or_cancels_running_update(self):
        self.enqueue(5)
        self.assertFalse(self.queue.cancel('0'))
        self.assertTrue(self.queue.cancel('3'))
        self.assertFalse(self.queue.cancel('3'))
        self.page._set_rows_status('0', 'success')
        self.flush()
        self.assertEqual(self.page.started, ['0', '1', '2', '4'])
        self.assertTrue(all(row['status'] == 'ready' for row in self.page.rows if row['id'] == '3'))

    def test_queue_copies_configuration_without_retaining_widgets(self):
        row = self.page.add('fixture')
        row['table'] = object()
        row['row'] = 8
        self.queue.enqueue(row)
        row['node']['update']['strategy'] = 'download_only'
        queued = self.queue._waiting['fixture']['row']
        self.assertNotIn('table', queued)
        self.assertNotIn('row', queued)
        self.assertEqual(queued['node']['update']['strategy'], 'extract_copy')
        self.queue.cancel('fixture')
        self.flush()
        self.assertFalse(self.queue.busy)

    def test_windows_patch_tasks_remain_serial_without_blocking_normal_updates(self):
        for sid, key in [('patch1', 'windows_patch'), ('patch2', 'windows_patch'), ('normal1', ''), ('normal2', '')]:
            self.queue.enqueue(self.page.add(sid), exclusive_key=key)
        self.flush()
        self.assertEqual(self.page.started, ['patch1', 'normal1', 'normal2'])
        self.page._set_rows_status('normal1', 'success')
        self.flush()
        self.assertEqual(self.queue.status('patch2'), 'queued')
        self.page._set_rows_status('patch1', 'success')
        self.flush()
        self.assertEqual(self.page.started[-1], 'patch2')

    def test_start_exception_releases_slot_and_queue_continues(self):
        def begin(row):
            if row['id'] == '0':
                raise OSError('fixture failure')
        self.page.on_begin = begin
        with patch('logging.Logger.exception'):
            self.enqueue(4)
        self.assertEqual(self.page.started, ['0', '1', '2', '3'])
        self.assertFalse(self.queue.contains('0'))
        self.page._append_info.assert_called_once()

    def test_modal_event_reentry_does_not_start_nested_preflight(self):
        self.page.on_begin = lambda row: self.app.processEvents()
        self.enqueue(5)
        self.assertEqual(self.page.started, ['0', '1', '2'])
        self.assertEqual(len(self.queue._active), 3)

    def test_updates_enter_preflight_without_generic_confirmation(self):
        controller = UpdatePreflightController(self.page)
        self.page.config_manager = Mock()
        self.page.on_begin = lambda row: controller.begin(row, Path('fixture.zip'), {}, 'extract_copy', Mock())
        with patch('modules.main_pages.update_preflight_controller.build_current_base_stylesheet', return_value=''), patch.object(
            controller, '_start_process_plan_scan'
        ) as scan, patch('modules.main_pages.update_confirmations.create_themed_confirm_dialog') as dialog:
            self.enqueue(5)
        self.assertEqual(self.page.started, ['0', '1', '2'])
        self.assertEqual(scan.call_count, 3)
        self.assertEqual(list(self.queue._waiting), ['3', '4'])
        dialog.assert_not_called()

    def test_async_preflight_failure_and_exception_release_slots(self):
        controller = UpdatePreflightController(self.page)
        self.enqueue(5)
        row = self.page.row_by_id['0']
        controller._pending_process_preflights['0'] = (row, Path('fixture.zip'), {}, 'extract_copy', Mock(), '')
        controller._on_process_plan_scanned('0', {'error': 'fixture failure'})
        self.flush()
        self.assertEqual(self.page.started[-1], '3')
        controller._pending_process_preflights['1'] = (row, Path('fixture.zip'), {}, 'extract_copy', Mock(), '')
        with patch('modules.main_pages.update_preflight_controller.confirm_process_close_plan', side_effect=OSError('fixture')), patch('logging.Logger.exception'):
            controller._on_process_plan_scanned('1', {})
        self.flush()
        self.assertEqual(self.page.started[-1], '4')
        self.assertFalse(controller._pending_process_preflights)

    def test_signature_cancel_and_process_close_failure_free_slots(self):
        controller = UpdatePreflightController(self.page)
        self.enqueue(5)
        row = self.page.row_by_id['0']
        with patch('modules.main_pages.update_preflight_controller.confirm_update_signature', return_value=(False, False)):
            controller._continue_after_process_preflight(row, Path('fixture.zip'), {}, 'extract_copy', Mock(), '')
        self.flush()
        self.assertEqual(self.page.started[-1], '3')
        controller._pending_process_preflights['1'] = (self.page.row_by_id['1'], Path('fixture.zip'), {}, 'extract_copy', Mock(), '')
        controller._on_process_close_finished('1', False, {'error': 'fixture close failure'})
        self.flush()
        self.assertEqual(self.page.started[-1], '4')
        self.assertFalse(controller._pending_process_preflights)

    def test_rescan_keeps_queued_and_running_status_across_tabs(self):
        self.enqueue(5)
        records = [SimpleNamespace(software_id=str(sid)) for sid in range(5)]
        self.page.position_items = [{'id': 'position'}]
        self.page.current_position_id = 'position'
        self.page.tab_position_ids = ['position']
        self.page.tables = {}
        self.page._select_position = Mock()
        for name in ('_rebuild_tabs', '_append_incomplete_download_warnings', '_append_unverified_windows_package_warnings', '_append_record_scan_notes', '_append_row'):
            setattr(self.page, name, Mock())
        def scan_rows(record, *args):
            row = {'id': record.software_id, 'status': 'ready'}
            return {'rows': [row], 'all_row': dict(row), 'primary_row': row}
        with patch('modules.main_pages.software_update_page.build_update_scan_rows', side_effect=scan_rows), \
                patch('logging.Logger.exception') as errors:
            SoftwareUpdatePage._apply_package_scan(self.page, UpdatePackageScanResult(
                records, 'position', [], [], [], []))
        errors.assert_not_called()
        self.assertEqual([row['status'] for row in self.page.rows if row['id'] == '3'], ['queued', 'queued'])
        self.assertEqual(self.page.row_by_id['0']['status'], 'checking_processes')
        self.assertEqual(len(self.page.started), 3)

    def test_missing_package_while_queued_does_not_start_preflight(self):
        self.page._preflight = Mock()
        self.page.on_begin = lambda row: SoftwareUpdatePage._begin_queued_update(self.page, row)
        self.enqueue(5)
        self.assertFalse(self.queue.busy)
        self.page._preflight.begin.assert_not_called()

    def test_waiting_controls_support_cancel_in_both_themes(self):
        self.enqueue(4)
        for light in (False, True):
            self.page.light_theme = light
            table = QTableWidget(1, 4, self.page)
            row = dict(self.page.row_by_id['3'], table=table, row=0)
            install_update_status_cell(self.page, row)
            buttons = table.cellWidget(0, 3).findChildren(QPushButton)
            by_text = {button.text(): button for button in buttons}
            self.assertFalse(by_text['等待中'].isEnabled())
            self.assertTrue(by_text['取消排队'].isEnabled())
            if light:
                by_text['取消排队'].click()
                self.assertFalse(self.queue.contains('3'))
            table.deleteLater()

    def test_result_does_not_refill_until_thread_has_finished_cleanup(self):
        release = Event()
        cleaned = []
        starts = []
        class Worker(QObject):
            finished = Signal(str, bool, str, str, list)
            progress = Signal(str, str)
            def __init__(self, row, manager):
                super().__init__()
                self.sid = row['id']
            @Slot()
            def run(self):
                self.finished.emit(self.sid, True, 'fixture success', '', [])
                release.wait(3)
                cleaned.append(self.sid)
        def begin(row):
            starts.append((row['id'], len(self.queue._active)))
            self.page._set_rows_status(row['id'], 'updating')
            start_update_worker(self.page, row)
        self.page.on_begin = begin
        try:
            with patch('modules.main_pages.update_thread_runner.UpdateWorker', Worker):
                self.enqueue(5)
                deadline = monotonic() + 2
                while not all(self.queue.status(str(sid)) == 'success' for sid in range(3)) and monotonic() < deadline:
                    self.tick()
                self.assertEqual(self.page.started, ['0', '1', '2'])
                self.assertEqual(self.queue.status('3'), 'queued')
                self.assertEqual(len(self.page._threads), 3)
                release.set()
                deadline = monotonic() + 3
                while self.page.has_background_activity() and monotonic() < deadline:
                    self.tick()
                self.assertFalse(self.page.has_background_activity())
                self.assertEqual(self.page.started, ['0', '1', '2', '3', '4'])
                self.assertEqual(set(cleaned), set(self.page.started))
                self.assertTrue(all(count <= 3 for _, count in starts))
                self.assertFalse(self.page._threads)
                self.assertFalse(self.page._workers)
        finally:
            release.set()
            deadline = monotonic() + 4
            while self.page._threads and monotonic() < deadline:
                self.tick()

    def test_preflight_result_waits_for_thread_cleanup_before_delivering(self):
        for closing in (False, True):
            with self.subTest(closing=closing):
                controller = UpdatePreflightController(self.page)
                release = Event()
                settled = []
                class Worker(QObject):
                    scan_finished = Signal(str, object)
                    finished = Signal(str, bool, object)

                    def __init__(self, software_id, *args, **kwargs):
                        super().__init__()
                        self.sid = software_id

                    @Slot()
                    def run(self):
                        if closing:
                            self.finished.emit(self.sid, True, {})
                        else:
                            self.scan_finished.emit(self.sid, {})
                        release.wait(3)
                        settled.append(self.sid)

                def deliver(sid, *args):
                    self.assertEqual(QThread.currentThread(), self.app.thread())
                    self.assertIn(sid, settled)
                    self.assertNotIn(sid, self.page._preflight_threads)
                    controller._pending_process_preflights.pop(sid, None)
                    self.page._set_rows_status(sid, 'ready')

                controller._on_process_plan_scanned = Mock(side_effect=deliver)
                controller._on_process_close_finished = Mock(side_effect=deliver)
                def begin(row):
                    if closing:
                        controller._start_process_close_worker(row, Path('fixture.zip'), {}, 'extract_copy', Mock(), '', {'all_pids': []})
                    else:
                        controller._start_process_plan_scan(row, Path('fixture.zip'), {}, 'extract_copy', Mock(), '')
                self.page.on_begin = begin
                self.page.started.clear()
                try:
                    with patch('modules.main_pages.update_preflight_controller.UpdateProcessPreflightWorker', Worker):
                        self.enqueue(5)
                        deadline = monotonic() + 2
                        while len(controller._worker_results) < 3 and monotonic() < deadline:
                            self.tick()
                        self.assertEqual(len(controller._worker_results), 3)
                        self.assertEqual(self.page.started, ['0', '1', '2'])
                        self.assertEqual(len(self.page._preflight_threads), 3)
                        controller._on_process_plan_scanned.assert_not_called()
                        controller._on_process_close_finished.assert_not_called()
                        release.set()
                        deadline = monotonic() + 3
                        while self.page.has_background_activity() and monotonic() < deadline:
                            self.tick()
                        self.assertFalse(self.page.has_background_activity())
                        self.assertEqual(self.page.started, ['0', '1', '2', '3', '4'])
                        self.assertFalse(controller._worker_results)
                        self.assertFalse(controller._pending_process_preflights)
                        self.assertFalse(self.page._preflight_workers)
                finally:
                    release.set()
                    deadline = monotonic() + 4
                    while self.page._preflight_threads and monotonic() < deadline:
                        self.tick()


if __name__ == '__main__':
    unittest.main()
