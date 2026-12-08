"""更新页异步扫描定向回归：隔离配置和包目录，不执行安装、联网或用户清理。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from contextlib import ExitStack
import json
from pathlib import Path
from threading import Event
from time import monotonic, sleep
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QThread, QTimer
from PySide6.QtWidgets import QApplication, QPushButton
from shiboken6 import isValid

from modules import resources_rc
from modules.config_manager import ConfigManager, DownloadConfigManager
from modules.config_services.software_items_manager import SoftwareItemsConfigManager
from modules.main_pages.software_update_page import SoftwareUpdatePage
from modules.main_pages.update_package_scan_controller import UpdatePackageScanController
from modules.main_pages.update_package_scan_worker import UpdatePackageScanOutcome, UpdatePackageScanWorker
from modules.ui_scale_manager import UiScaleManager
from modules.update_services.update_package_scanner import UpdatePackageScanner
from modules.update_services.update_scan_input import (
    UpdateScanCancelled, capture_update_scan_input,
)
from modules.update_services.update_settings_manager import UpdateSettingsManager


class ScanTestCase(unittest.TestCase):
    """临时目录位置由运行命令的 TEMP/TMP 决定，不依赖开发者个人目录。"""
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='winbox-scan-test-')
        self.root = Path(temporary.name)
        self.addCleanup(temporary.cleanup)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.controllers = []
        self.gates = []
        self.pages = []
        self.addCleanup(self.cleanup_qt)

    def until(self, condition, seconds=5):
        deadline = monotonic() + seconds
        while not condition() and monotonic() < deadline:
            self.app.processEvents()
            sleep(0.001)
        self.assertTrue(condition(), 'Qt task did not settle before the test deadline')

    def cleanup_qt(self):
        for gate in self.gates:
            gate.set()
        for controller in self.controllers:
            controller.shutdown()
        self.until(lambda: all(not item.active for item in self.controllers))
        for page in self.pages:
            page.deleteLater()
        for controller in self.controllers:
            if isValid(controller) and controller.parent() is None:
                controller.deleteLater()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def controller(self, prepare, **kwargs):
        controller = UpdatePackageScanController(prepare, **kwargs)
        self.controllers.append(controller)
        return controller

    def fixtures(self, count=1, packages=1):
        """真实 manager 配合显式临时路径；旧软件配置用于验证主线程迁移。"""
        download_root = self.root / 'packages'
        download_root.mkdir(exist_ok=True)
        nodes = []
        for index in range(count):
            node = dict(type='software', id=str(index), name=f'Software-{index}', enabled=True,
                        script=str(self.root / 'user_scripts' / 'fixture.py'),
                        update=dict(strategy='extract_copy', display_position_ids=['host', 'vm']))
            nodes.append(node)
            directory = download_root / node['name']
            directory.mkdir(exist_ok=True)
            for package in range(packages):
                (directory / f'fixture-{package}-x64.zip').write_bytes(b'fixture only')
        software_path = self.root / 'software.json'
        software_path.write_text(json.dumps({'items': nodes}), encoding='utf-8')
        download = DownloadConfigManager(self.root / 'download.ini')
        config = download.load(migrate=False)
        config.set('download', 'download_dir', str(download_root))
        download.save(config)
        # 保留真实配置读取/迁移，只把根目录归一化指向本次已创建的隔离目录。
        self.stack.enter_context(patch.object(download, 'normalized_download_dir', return_value=download_root))
        software = SoftwareItemsConfigManager(software_path)
        settings = UpdateSettingsManager(self.root / 'update.json')
        return download, software, settings

    def page(self, count=1, packages=1):
        download, software, settings = self.fixtures(count, packages)
        module = 'modules.main_pages.software_update_page.'
        for name, manager in [('ConfigManager', ConfigManager(self.root / 'settings.ini')),
                              ('DownloadConfigManager', download),
                              ('SoftwareItemsConfigManager', software), ('UpdateSettingsManager', settings)]:
            self.stack.enter_context(patch(module + name, return_value=manager))
        self.stack.enter_context(patch('modules.main_pages.update_page_styles.generate_dark_icon_file',
                                      return_value=str(self.root / 'arrow.png')))
        page = SoftwareUpdatePage(runtime=Mock(), scale_manager=UiScaleManager(100))
        self.pages.append(page)
        self.controllers.append(page.package_scan)
        self.until(lambda: not page._initial_scan_pending and not page.package_scan.active)
        self.assertEqual(len(page.row_by_id), count)
        return page

    def gated_factory(self, releases, cleaned, started):
        """故意先发结果再阻塞 run 收尾，验证不能用结果信号代替真实 finished。"""
        self.gates.extend(releases)
        class Worker(UpdatePackageScanWorker):
            def run(worker):
                index = len(started)
                started.append(worker._input)
                worker.completed.emit(UpdatePackageScanOutcome(result=worker._input))
                releases[index].wait(4)
                cleaned.append(worker._input)
        return Worker


class ScanControllerTests(ScanTestCase):
    def test_request_during_prepare_only_launches_latest_snapshot(self):
        """准备输入期间再次刷新时，过期快照不能启动线程或交付结果。"""
        prepared, started, cleaned = [], [], []
        release = Event()
        release.set()
        def prepare():
            value = len(prepared)
            prepared.append(value)
            if value == 0:
                controller.request()
                controller.request()
            return value
        controller = self.controller(prepare, worker_factory=self.gated_factory([release], cleaned, started))
        delivered = []
        controller.resultReady.connect(delivered.append)
        controller.request()
        self.until(lambda: not controller.active)
        self.assertEqual(prepared, [0, 1])
        self.assertEqual(started, [1])
        self.assertEqual(delivered, [1])

    def test_cancel_or_shutdown_during_prepare_never_launches_worker(self):
        """输入准备的回调取消或退出时，仍需恢复空闲且不启动后台任务。"""
        for action in ('cancel', 'shutdown'):
            with self.subTest(action=action):
                factory, delivered, errors, idle = Mock(), Mock(), Mock(), Mock()
                def prepare():
                    controller.request()
                    getattr(controller, action)()
                    return 'discarded'
                controller = self.controller(prepare, worker_factory=factory)
                controller.resultReady.connect(delivered)
                controller.failed.connect(errors)
                controller.idle.connect(idle)
                controller.request()
                self.assertFalse(controller.active)
                factory.assert_not_called()
                delivered.assert_not_called()
                errors.assert_not_called()
                idle.assert_called_once()

    def test_result_callback_can_request_again_without_false_idle(self):
        """交付结果时立刻刷新，旧轮收尾不能误报空闲或覆盖新线程。"""
        releases, started, cleaned = [Event(), Event()], [], []
        releases[0].set()
        prepared, delivered, idle = [], [], Mock()
        def prepare():
            prepared.append(len(prepared))
            return prepared[-1]
        controller = self.controller(prepare, worker_factory=self.gated_factory(releases, cleaned, started))
        def receive(value):
            delivered.append(value)
            if value == 0:
                controller.request()
        controller.resultReady.connect(receive)
        controller.idle.connect(idle)
        controller.request()
        self.until(lambda: len(started) == 2)
        self.assertTrue(controller.active)
        idle.assert_not_called()
        releases[1].set()
        self.until(lambda: not controller.active)
        self.assertEqual(delivered, [0, 1])
        idle.assert_called_once()

    def test_thread_without_outcome_fails_once_and_releases_ownership(self):
        """线程异常地没有交付结果时，报告失败且正常释放线程对象。"""
        class Worker(UpdatePackageScanWorker):
            def run(worker):
                return
        controller = self.controller(lambda: None, worker_factory=Worker)
        errors, delivered, idle = Mock(), Mock(), Mock()
        controller.failed.connect(errors)
        controller.resultReady.connect(delivered)
        controller.idle.connect(idle)
        controller.request()
        self.until(lambda: not controller.active)
        errors.assert_called_once()
        self.assertIn('未返回结果', errors.call_args.args[0])
        delivered.assert_not_called()
        idle.assert_called_once()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertEqual(controller.findChildren(QThread), [])

    def test_event_loop_responds_and_busy_remains_until_real_thread_finished(self):
        release, cleaned, started = Event(), [], []
        controller = self.controller(lambda: 'first', worker_factory=self.gated_factory([release], cleaned, started))
        delivered = []
        controller.resultReady.connect(lambda value: delivered.append((value, QThread.currentThread(), list(cleaned))))
        controller.request()
        self.until(lambda: controller._outcome is not None)
        self.assertTrue(controller.active)
        self.assertTrue(controller._thread.isRunning())
        self.assertEqual(delivered, [])
        button = QPushButton()
        clicked = Mock()
        button.clicked.connect(clicked)
        QTimer.singleShot(0, button.click)
        self.until(lambda: clicked.called)
        self.assertTrue(controller.active)
        release.set()
        self.until(lambda: not controller.active)
        self.assertEqual(delivered, [('first', self.app.thread(), ['first'])])
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertEqual(controller.findChildren(QThread), [])
        button.deleteLater()

    def test_many_requests_run_first_and_latest_without_stale_render(self):
        releases, cleaned, started = [Event(), Event()], [], []
        latest = [0]
        prepare = Mock(side_effect=lambda: latest[0])
        controller = self.controller(prepare, worker_factory=self.gated_factory(releases, cleaned, started))
        delivered = []
        controller.resultReady.connect(delivered.append)
        controller.request()
        self.until(lambda: controller._outcome is not None)
        for value in range(1, 21):
            latest[0] = value
            controller.request()
        self.assertEqual(started, [0])
        self.assertEqual(prepare.call_count, 1)
        releases[0].set()
        self.until(lambda: len(started) == 2 and controller._outcome is not None)
        self.assertEqual(started, [0, 20])
        self.assertEqual(cleaned, [0])
        self.assertEqual(delivered, [])
        releases[1].set()
        self.until(lambda: not controller.active)
        self.assertEqual(delivered, [20])
        self.assertEqual(prepare.call_count, 2)

    def test_cancel_clears_pending_and_shutdown_rejects_new_requests(self):
        release, cleaned, started = Event(), [], []
        controller = self.controller(lambda: 1, worker_factory=self.gated_factory([release], cleaned, started))
        delivered, errors = Mock(), Mock()
        controller.resultReady.connect(delivered)
        controller.failed.connect(errors)
        controller.request()
        self.until(lambda: controller._outcome is not None)
        controller.request()
        controller.cancel()
        self.assertTrue(controller.active)
        self.assertTrue(controller._cancel_event.is_set())
        controller.shutdown()
        controller.request()
        release.set()
        self.until(lambda: not controller.active)
        self.assertEqual(started, [1])
        delivered.assert_not_called()
        errors.assert_not_called()

    def test_prepare_constructor_and_start_exceptions_release_unstarted_objects(self):
        for failure in ('prepare', 'construct', 'adopt', 'start'):
            with self.subTest(failure=failure):
                threads = []
                class BrokenStart(UpdatePackageScanWorker):
                    def setParent(worker, parent):
                        if failure == 'adopt':
                            raise OSError('parent fixture')
                        return super().setParent(parent)

                    def start(worker):
                        raise OSError('start fixture')
                def factory(*args):
                    if failure == 'construct':
                        raise OSError('construct fixture')
                    worker = BrokenStart(*args)
                    threads.append(worker)
                    return worker
                prepare = Mock(side_effect=OSError('prepare fixture')) if failure == 'prepare' else lambda: None
                controller = self.controller(prepare, worker_factory=factory)
                errors = Mock()
                controller.failed.connect(errors)
                with patch('logging.Logger.exception'):
                    controller.request()
                self.assertFalse(controller.active)
                errors.assert_called_once()
                self.app.processEvents()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                self.assertTrue(all(not isValid(thread) for thread in threads))

    def test_start_exception_after_launch_keeps_thread_until_finished(self):
        release, cleaned, started = Event(), [], []
        base = self.gated_factory([release], cleaned, started)
        class Worker(base):
            def start(worker):
                super().start()
                raise OSError('failure after launch')
        controller = self.controller(lambda: 1, worker_factory=Worker)
        errors, delivered = Mock(), Mock()
        controller.failed.connect(errors)
        controller.resultReady.connect(delivered)
        with patch('logging.Logger.exception'):
            controller.request()
        self.until(lambda: bool(started))
        self.assertTrue(controller.active)
        self.assertTrue(controller._cancel_event.is_set())
        release.set()
        self.until(lambda: not controller.active)
        errors.assert_called_once()
        delivered.assert_not_called()

    def test_start_exception_after_fast_finish_does_not_deliver_or_fail_twice(self):
        class Worker(UpdatePackageScanWorker):
            def run(worker):
                worker.completed.emit(UpdatePackageScanOutcome(result=1))

            def start(worker):
                super().start()
                deadline = monotonic() + 2
                while not worker.isFinished() and monotonic() < deadline:
                    sleep(0.001)
                if not worker.isFinished():
                    raise AssertionError('test thread did not finish')
                raise OSError('failure after fast completion')
        controller = self.controller(lambda: 1, worker_factory=Worker)
        errors, delivered = Mock(), Mock()
        controller.failed.connect(errors)
        controller.resultReady.connect(delivered)
        with patch('logging.Logger.exception'):
            controller.request()
        self.assertTrue(controller.active)
        self.until(lambda: not controller.active)
        self.app.processEvents()
        errors.assert_called_once()
        delivered.assert_not_called()

    def test_real_worker_uses_snapshot_and_never_constructs_or_calls_managers(self):
        download, software, settings = self.fixtures()
        calls, writes, scanners = [], [], []
        def tracked(manager, name):
            original = getattr(manager, name)
            def invoke(*args, **kwargs):
                self.assertEqual(QThread.currentThread(), self.app.thread())
                calls.append((type(manager).__name__, name))
                return original(*args, **kwargs)
            self.stack.enter_context(patch.object(manager, name, side_effect=invoke))
        for manager in (download, software, settings):
            for name in ('load', 'save'):
                tracked(manager, name)
        original_open = Path.open
        def guarded_open(path, mode='r', *args, **kwargs):
            if any(flag in mode for flag in 'wax+'):
                self.assertEqual(QThread.currentThread(), self.app.thread())
                writes.append(path)
            return original_open(path, mode, *args, **kwargs)
        self.stack.enter_context(patch.object(Path, 'open', guarded_open))
        for name, manager_class in (('DownloadConfigManager', DownloadConfigManager),
                                    ('SoftwareItemsConfigManager', SoftwareItemsConfigManager),
                                    ('UpdateSettingsManager', UpdateSettingsManager)):
            self.stack.enter_context(patch('modules.update_services.update_package_scanner.' + name,
                                          wraps=manager_class,
                                          side_effect=AssertionError('worker constructed manager')))
        original_scan = UpdatePackageScanner.scan
        def scan(scanner, **kwargs):
            self.assertNotEqual(QThread.currentThread(), self.app.thread())
            self.assertIsNone(scanner.download_manager)
            self.assertIsNone(scanner.software_manager)
            self.assertIsNone(scanner.update_settings_manager)
            scanners.append(scanner)
            return original_scan(scanner, **kwargs)
        self.stack.enter_context(patch.object(UpdatePackageScanner, 'scan', scan))
        controller = self.controller(lambda: capture_update_scan_input(download, software, settings))
        delivered = []
        controller.resultReady.connect(delivered.append)
        for _ in range(2):
            controller.request()
            self.until(lambda: not controller.active)
        self.assertEqual(len(delivered), 2)
        self.assertEqual(len(delivered[0].records), 1)
        self.assertIsNot(scanners[0], scanners[1])
        self.assertIn(('SoftwareItemsConfigManager', 'save'), calls)
        self.assertIn(('DownloadConfigManager', 'save'), calls)
        self.assertTrue(writes)
        data = software.load()
        with patch.object(software, 'load', return_value=data):
            snapshot = capture_update_scan_input(download, software, settings)
        data['items'][0]['name'] = 'mutated after capture'
        self.assertEqual(snapshot.items[0].node['name'], 'Software-0')

    def test_real_scanner_cancels_between_files_and_sync_api_still_works(self):
        managers = self.fixtures(packages=20)
        snapshot = capture_update_scan_input(*managers)
        scanner = UpdatePackageScanner(scan_input=snapshot)
        count = [0]
        def cancel():
            count[0] += 1
            if count[0] == 10:
                raise UpdateScanCancelled()
        with self.assertRaises(UpdateScanCancelled):
            scanner.scan(cancel_check=cancel)
        self.assertIsNone(scanner._cancel_check)
        self.assertEqual(scanner.scan()[0].package_count, 20)

    def test_snapshot_matches_sync_for_nested_items_custom_paths_extensions_and_warnings(self):
        download, software, settings = self.fixtures(count=4, packages=2)
        config = software.load()
        nodes = config['items']
        nodes[0]['download_location'] = dict(enabled=True, mode='subdir', path='nested/custom')
        custom = self.root / 'packages' / 'nested' / 'custom'
        custom.mkdir(parents=True)
        (custom / 'custom-x64.bundle').write_bytes(b'fixture')
        incomplete = self.root / 'packages' / nodes[1]['name']
        (incomplete / 'fixture-0-x64.zip.aria2').write_bytes(b'fixture')
        nodes[2]['download_location'] = dict(enabled=True, mode='subdir', path='../outside')
        nodes[3]['enabled'] = False
        config['items'] = [dict(type='folder', children=nodes[:2]), *nodes[2:]]
        software.save(config)
        settings.save({'package_scan': {'custom_extensions': ['.bundle']}})
        snapshot = capture_update_scan_input(download, software, settings)
        synchronous = UpdatePackageScanner(download, software, settings)
        isolated = UpdatePackageScanner(scan_input=snapshot)
        records = isolated.scan()
        self.assertEqual(records, synchronous.scan())
        self.assertEqual([item.software_id for item in records], ['0'])
        self.assertEqual(records[0].package_path, custom / 'custom-x64.bundle')
        self.assertEqual(isolated.skipped_incomplete_downloads, synchronous.skipped_incomplete_downloads)
        self.assertEqual(isolated.invalid_download_locations, synchronous.invalid_download_locations)
        self.assertEqual(len(isolated.skipped_incomplete_downloads), 1)
        self.assertEqual(len(isolated.invalid_download_locations), 1)
        # 下载页仍只排除同名未完成包，不因目录中另一个 .aria2 而跳过整个软件。
        completed = synchronous.scan_completed_packages([('1', nodes[1], incomplete)])
        self.assertEqual(completed, {'1': [incomplete / 'fixture-1-x64.zip']})

    def test_timeout_after_blocking_io_is_reported_after_it_returns(self):
        managers = self.fixtures()
        snapshot = capture_update_scan_input(*managers)
        entered, release = Event(), Event()
        self.gates.append(release)
        original_find = UpdatePackageScanner._find_packages
        def blocked(scanner, *args):
            entered.set()
            release.wait(4)
            return original_find(scanner, *args)
        with patch.object(UpdatePackageScanner, '_find_packages', blocked):
            controller = self.controller(lambda: snapshot, timeout_seconds=0.05)
            errors, delivered = Mock(), Mock()
            controller.failed.connect(errors)
            controller.resultReady.connect(delivered)
            controller.request()
            self.until(entered.is_set)
            sleep(0.07)
            self.app.processEvents()
            self.assertTrue(controller.active)
            errors.assert_not_called()
            release.set()
            self.until(lambda: not controller.active)
        errors.assert_called_once()
        self.assertIn('超时', errors.call_args.args[0])
        delivered.assert_not_called()


class ScanPageTests(ScanTestCase):
    def test_prepare_and_scan_failures_keep_actual_existing_table(self):
        page = self.page()
        rows, tables = page.rows, page.tables
        for action in ('prepare', 'scan'):
            with self.subTest(action=action):
                target = page.software_manager if action == 'prepare' else UpdatePackageScanner
                name = 'load' if action == 'prepare' else 'scan'
                with patch.object(target, name, side_effect=OSError(action + ' fixture')), patch('logging.Logger.exception'):
                    page.scan_packages()
                    self.until(lambda: not page.package_scan.active)
                self.assertIs(page.rows, rows)
                self.assertIs(page.tables, tables)
                self.assertEqual(tables['vm'].rowCount(), 1)
                self.assertIn('失败', page.info_panel.info_box.toPlainText())

    def test_refresh_mode_switch_and_current_theme_preserve_running_and_queued_state(self):
        page = self.page(count=4, packages=2)
        page._begin_queued_update = Mock()
        for row in list(page.row_by_id.values()):
            page._update_queue.enqueue(row)
        self.until(lambda: len(page._update_queue._active) == 3)
        selected = page.row_by_id['0']['packages'][-1]
        page.row_by_id['0']['package_path'] = str(selected)
        page._set_rows_status('0', 'updating')
        queued = list(page._update_queue._waiting)
        active = list(page._update_queue._active)
        tables = page.tables
        entered, release = Event(), Event()
        self.gates.append(release)
        original = UpdatePackageScanner.scan
        def blocked(scanner, **kwargs):
            entered.set()
            release.wait(4)
            return original(scanner, **kwargs)
        applied = Mock(wraps=page._populate_package_scan)
        with patch.object(UpdatePackageScanner, 'scan', blocked), patch.object(page, '_populate_package_scan', applied):
            page.scan_packages()
            self.until(entered.is_set)
            self.assertTrue(page.has_background_activity())
            page.set_host_mode(True)
            for _ in range(5):
                page.scan_packages()
            self.assertIs(page.tables, tables)
            release.set()
            self.until(lambda: not page.package_scan.active)
        applied.assert_called_once()
        self.assertEqual(page.tab_position_ids, ['host', '_all_'])
        self.assertEqual([row['status'] for row in page.rows if row['id'] == '0'], ['updating', 'updating'])
        self.assertEqual([row['status'] for row in page.rows if row['id'] == '3'], ['queued', 'queued'])
        self.assertEqual(page.row_by_id['0']['package_path'], selected)
        self.assertEqual(list(page._update_queue._waiting), queued)
        self.assertEqual(list(page._update_queue._active), active)
        # 使用原页面主题、缩放和行构建器，在四种组合下验证正常结果交付。
        for light in (False, True):
            for scale in (100, 175):
                page.resize(550, 340)
                page.show()
                page.scale_manager = UiScaleManager(scale)
                page.set_light_theme(light, force=True)
                page.apply_scale()
                page.scan_packages()
                self.until(lambda: not page.package_scan.active)
                self.assertEqual(page.tables['host'].rowCount(), 4)
                self.assertEqual(page.tables['host'].rowHeight(0), page.scale_manager.px(48))
                self.assertEqual(page.row_by_id['0']['status'], 'updating')
        page.set_host_mode(False)
        self.until(lambda: not page.package_scan.active)
        self.assertEqual(page.tab_position_ids, ['vm', '_all_'])

    def test_empty_result_keeps_usable_tabs_and_notifies_runtime(self):
        page = self.page(count=0)
        page.resize(550, 340)
        page.show()
        self.app.processEvents()
        self.assertFalse(page.has_background_activity())
        self.assertEqual(page.tab_position_ids, ['vm', '_all_'])
        self.assertTrue(all(table.rowCount() == 0 for table in page.tables.values()))
        self.assertTrue(page.scan_btn.isEnabled())
        self.assertGreaterEqual(page.runtime.notify_activity_changed.call_count, 2)

    def test_cancel_and_timeout_keep_table_and_render_error_is_explicit(self):
        page = self.page()
        rows, tables = page.rows, page.tables
        entered, release = Event(), Event()
        self.gates.append(release)
        original = UpdatePackageScanner.scan
        def blocked(scanner, **kwargs):
            entered.set()
            release.wait(4)
            return original(scanner, **kwargs)
        with patch.object(UpdatePackageScanner, 'scan', blocked):
            page.scan_packages()
            self.until(entered.is_set)
            page.package_scan.cancel()
            self.assertTrue(page.has_background_activity())
            release.set()
            self.until(lambda: not page.package_scan.active)
        self.assertFalse(page.has_background_activity())
        self.assertIs(page.rows, rows)
        self.assertIs(page.tables, tables)
        page.package_scan._timeout_seconds = 0
        page.scan_packages()
        self.until(lambda: not page.package_scan.active)
        self.assertIs(page.tables, tables)
        self.assertIn('超时', page.info_panel.info_box.toPlainText())
        page.package_scan._timeout_seconds = 30
        with patch.object(page, '_append_row', side_effect=ValueError('render fixture')), patch('logging.Logger.exception') as log:
            page.scan_packages()
            self.until(lambda: not page.package_scan.active)
        log.assert_called_once()
        self.assertTrue(page.updatesEnabled())
        self.assertIn('列表可能不完整', page.info_panel.info_box.toPlainText())


if __name__ == '__main__':
    unittest.main()
