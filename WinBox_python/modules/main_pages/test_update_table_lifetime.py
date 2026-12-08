"""更新表格视口控件回归；配置和安装包均为隔离样本，不执行真实更新。"""

from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QAbstractItemView, QMenu, QPushButton
from shiboken6 import isValid

from modules.main_pages.test_update_package_scan import ScanTestCase
from modules.main_pages.update_package_scan_worker import UpdatePackageScanResult
from modules.main_pages.update_icon_helper import themed_update_software_icon
from modules.ui_scale_manager import UiScaleManager
from modules.update_services.update_package_scanner import UpdatePackageScanner


class UpdateTableLifetimeTests(ScanTestCase):
    def flush(self):
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def show_table(self, page):
        page.resize(760, 380)
        page.show()
        self.flush()
        return page.tables[page.current_position_id]

    def test_hidden_tables_keep_all_data_without_buttons_and_scroll_releases_old_cells(self):
        page = self.page(count=60, packages=2)
        for table in page.tables.values():
            self.assertEqual(table.rowCount(), 60)
            self.assertTrue(all(table.cellWidget(row, 3) is None for row in range(60)))
        table = self.show_table(page)
        old_cell = table.cellWidget(0, 3)
        old_menu = table.cellWidget(0, 1).findChild(QMenu)
        self.assertIsNotNone(old_cell)
        self.assertIsNone(table.cellWidget(50, 3))
        table.scrollToItem(table.item(50, 0), QAbstractItemView.PositionAtCenter)
        self.flush()
        self.assertIsNotNone(table.cellWidget(50, 3))
        self.assertFalse(isValid(old_cell))
        self.assertFalse(isValid(old_menu))
        self.assertEqual(len(page.row_by_id), 60)
        self.assertLess(sum(table.cellWidget(row, 3) is not None for row in range(60)), 15)
        self.assertLess(len(page.findChildren(QMenu)), 15)

    def test_hidden_status_and_menu_selection_survive_scrolling_and_tab_switch(self):
        page = self.page(count=40, packages=2)
        table = self.show_table(page)
        data = next(row for row in page.rows if row.get('table') is table and row['row'] == 0)
        menu = table.cellWidget(0, 1).findChild(QMenu)
        selected = menu.actions()[-1]
        selected_path = selected.data()
        menu.triggered.emit(selected)
        self.assertEqual(str(data['package_path']), selected_path)
        self.assertEqual(table.item(0, 1).text(), selected.text())
        page._set_rows_status('30', 'queued')
        self.assertIsNone(table.cellWidget(30, 3))
        table.scrollToItem(table.item(30, 0), QAbstractItemView.PositionAtCenter)
        self.flush()
        buttons = {button.text(): button for button in table.cellWidget(30, 3).findChildren(QPushButton)}
        self.assertFalse(buttons['等待中'].isEnabled())
        self.assertTrue(buttons['取消排队'].isEnabled())
        page._select_position('_all_')
        self.flush()
        self.assertTrue(all(table.cellWidget(row, 3) is None for row in range(40)))
        page._select_position('vm')
        table.scrollToTop()
        self.flush()
        menu = table.cellWidget(0, 1).findChild(QMenu)
        self.assertEqual([action.data() for action in menu.actions() if action.isChecked()], [selected_path])
        self.assertEqual(str(data['package_path']), selected_path)

    def test_entering_viewport_uses_current_theme_scale_and_live_button_row(self):
        page = self.page(count=40)
        page.start_update = Mock()
        for light, scale in ((False, 100), (True, 175)):
            page.hide()
            self.flush()
            page.scale_manager = UiScaleManager(scale)
            page.set_light_theme(light, force=True)
            page.apply_scale()
            table = self.show_table(page)
            table.scrollToBottom()
            self.flush()
            cell = table.cellWidget(39, 3)
            self.assertIsNotNone(cell)
            button = cell.findChild(QPushButton)
            self.assertEqual(button._light_theme, light)
            self.assertEqual(table.rowHeight(39), page.scale_manager.px(48))
            button.click()
            self.assertEqual(page.start_update.call_args.args[0]['id'], '39')

    def test_render_reuses_scan_timestamps_and_user_selection_refreshes_them(self):
        page = self.page(count=3, packages=2)
        snapshot = page._prepare_package_scan()
        scanner = UpdatePackageScanner(scan_input=snapshot)
        records = scanner.scan()
        self.assertTrue(all(len(record.package_mtimes) == 2 for record in records))
        result = UpdatePackageScanResult(records, snapshot.default_position, [], [], [], [])
        package_paths = {package for record in records for package in record.packages}
        original = Path.stat
        accesses = []

        def stat(path, *args, **kwargs):
            if path in package_paths:
                accesses.append(path)
            return original(path, *args, **kwargs)

        with patch.object(Path, 'stat', stat):
            page._apply_package_scan(result)
            table = self.show_table(page)
        self.assertEqual(accesses, [])
        for record in records:
            row = next(row for row in page.rows if row['id'] == record.software_id and row.get('table') is table)
            expected = datetime.fromtimestamp(record.package_mtimes[record.package_path]).strftime('%m-%d %H:%M')
            self.assertEqual(table.item(row['row'], 2).text(), expected)
        # 用户主动换包时重新读时间，避免永远显示首次扫描的值。
        menu = table.cellWidget(0, 1).findChild(QMenu)
        target = menu.actions()[-1]
        with patch.object(Path, 'stat', stat):
            menu.triggered.emit(target)
        self.assertEqual(accesses, [Path(target.data())])
        with patch.object(Path, 'stat', side_effect=FileNotFoundError('fixture removed')):
            menu.triggered.emit(menu.actions()[0])
        self.assertEqual(table.item(0, 2).text(), '--')
        page.hide()
        self.flush()
        page.show()
        self.flush()
        self.assertEqual(table.item(0, 2).text(), '--')

    def test_reused_builtin_icons_keep_original_pixels_at_all_scales(self):
        for script_type, name in (('bat', 'cil-terminal.png'), ('python', 'cil-cloud-download.png')):
            reference = QIcon(':/icons/images/icons/' + name)
            for light in (False, True):
                actual = themed_update_software_icon({'script_type': script_type}, Mock(), light)
                for size in (26, 32, 39, 46):
                    first = reference.pixmap(QSize(size, size)).toImage()
                    second = actual.pixmap(QSize(size, size)).toImage()
                    self.assertEqual(first.size(), second.size())
                    self.assertEqual(bytes(first.constBits()), bytes(second.constBits()))

    def test_refresh_and_deletion_release_visible_controls_and_menu_closures(self):
        page = self.page(count=20, packages=2)
        table = self.show_table(page)
        old_cell = table.cellWidget(0, 3)
        old_menu = table.cellWidget(0, 1).findChild(QMenu)
        page.scan_packages()
        self.until(lambda: not page.package_scan.active)
        self.flush()
        self.assertFalse(isValid(table))
        self.assertFalse(isValid(old_cell))
        self.assertFalse(isValid(old_menu))
        page.hide()
        self.flush()
        self.assertEqual(page.findChildren(QMenu), [])
        for table in page.tables.values():
            self.assertTrue(all(table.cellWidget(row, 3) is None for row in range(20)))
