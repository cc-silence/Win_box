"""下载大小列和两页信息区的离屏回归，不启动下载或更新。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QEvent, QCoreApplication
from PySide6.QtWidgets import QApplication, QTableWidget, QTableWidgetItem

from modules.config_manager import ConfigManager
from modules.ui_scale_manager import UiScaleManager
from modules.main_pages.download.download_row_builder import DownloadRowBuilder
from modules.main_pages.download.download_size_cell import format_file_size, refresh_download_size
from modules.main_pages import software_download_page as download_page
from modules.main_pages import software_update_page as update_page


class DownloadSizePresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_units_at_boundaries(self):
        for size, expected in ((None, '--'), (-1, '--'), (0, '0 KB'), (1024, '1 KB'),
                               (1024 ** 2 - 1, '1024 KB'), (1024 ** 2, '1 MB'),
                               (1024 ** 3 - 1, '1024 MB'), (1024 ** 3, '1 G'), (1536 * 1024 ** 2, '1.5 G')):
            self.assertEqual(format_file_size(size), expected)

    def page(self, result):
        table = QTableWidget(1, 8)
        row = {'id': 'fixture', 'type': 'software'}
        page = SimpleNamespace(table=table, _check_results={'fixture': result}, _row_for_data=lambda data: 0)
        builder = DownloadRowBuilder(page)
        page._set_row_text = builder.set_row_text
        table.setItem(0, 6, QTableWidgetItem('fixture status'))
        self.addCleanup(table.deleteLater)
        return page, row

    def test_size_updates_in_place_without_touching_status(self):
        page, row = self.page({'download_url': 'fixture', 'file_size': 1024})
        refresh_download_size(page, row)
        item = page.table.item(0, 7)
        self.assertEqual(item.text(), '1 KB')
        self.assertEqual(item.textAlignment(), Qt.AlignCenter)
        refresh_download_size(page, row, task=SimpleNamespace(total_length=2097152, url='fixture'))
        self.assertIs(page.table.item(0, 7), item)
        self.assertEqual(item.text(), '2 MB')
        self.assertEqual(page.table.item(0, 6).text(), 'fixture status')

    def test_restored_download_uses_engine_size_without_a_detection_result(self):
        page, row = self.page({})
        refresh_download_size(page, row, task=SimpleNamespace(total_length=1024, url='fixture'))
        self.assertEqual(page.table.item(0, 7).text(), '1 KB')

    def test_multi_file_total_tracks_selection_and_rejects_partial_sum(self):
        result = {'downloads': [{'url': 'a', 'filename': 'a.xpi', 'file_size': 1024}, {'url': 'b', 'filename': 'b.xpi'}]}
        page, row = self.page(result)
        refresh_download_size(page, row)
        self.assertEqual(page.table.item(0, 7).text(), '--')
        row['_selected_multi_download_indexes'] = {0}
        refresh_download_size(page, row)
        self.assertEqual(page.table.item(0, 7).text(), '1 KB')
        row['_selected_multi_download_indexes'] = {0, 1}
        refresh_download_size(page, row, task=SimpleNamespace(total_length=2048, url='b'))
        self.assertEqual(page.table.item(0, 7).text(), '3 KB')
        self.assertIn('b.xpi', page.table.item(0, 7).toolTip())

    def test_two_pages_default_width_themes_scale_and_old_column_preferences(self):
        for light in (False, True):
            for level in (100, 150):
                with self.subTest(light=light, level=level), tempfile.TemporaryDirectory() as directory:
                    config = ConfigManager(Path(directory) / 'settings.ini')
                    data = config.load()
                    if not data.has_section('software_download_table'):
                        data.add_section('software_download_table')
                    data.set('software_download_table', 'widths_version', '7')
                    data.set('software_download_table', 'column_0', '390')
                    data.set('software_download_table', 'column_6', '280')
                    config.save(data)
                    with patch.object(download_page, 'ConfigManager', return_value=config), patch.object(
                        download_page.SoftwareDownloadPage, '_load_initial_items'
                    ), patch.object(update_page, 'ConfigManager', return_value=config), patch.object(
                        update_page.SoftwareUpdatePage, '_run_initial_scan'
                    ):
                        download = download_page.SoftwareDownloadPage(scale_manager=UiScaleManager(level))
                        update = update_page.SoftwareUpdatePage(scale_manager=UiScaleManager(level))
                        for page in (download, update):
                            page.resize(1700, 800)
                            page.set_light_theme(light, force=True)
                            page.show()
                        self.app.processEvents()
                        header = download.table.horizontalHeader()
                        visible = [header.logicalIndex(i) for i in range(header.count()) if not header.isSectionHidden(header.logicalIndex(i))]
                        self.assertEqual(visible, [0, 1, 2, 4, 5, 7, 6])
                        self.assertEqual(download.table.horizontalHeaderItem(7).text(), '大小')
                        self.assertEqual(download.table.columnWidth(7), download.scale_manager.px(85))
                        self.assertEqual(download._table_layout._logical_widths[0], 390)
                        self.assertEqual(download._table_layout._logical_widths[6], 280)
                        for page in (download, update):
                            self.assertLessEqual(page.right_panel.width(), max(285, page.scale_manager.px(225)))
                            self.assertGreaterEqual(page.right_panel.width(), page.scale_manager.px(220))
                            page.close()
                            page.deleteLater()
                        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == '__main__':
    unittest.main()
