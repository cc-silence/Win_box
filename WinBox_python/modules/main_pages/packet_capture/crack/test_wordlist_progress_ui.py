"""进度信息高度与后台剩余时间穿透验证，仅使用离屏页面和临时配置。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from pathlib import Path
from PySide6.QtCore import Qt
from modules.dialog_theme import create_themed_menu

from . import test_wordlist_tools_ui as fixtures
from ..capture_page_styles import CapturePageStyleManager


class WordlistProgressUiTests(unittest.TestCase):
    def test_source_location_menu_targets_right_clicked_file_in_both_themes(self):
        case = fixtures.WordlistToolsUiTests()
        case.setUpClass()
        case.setUp()
        try:
            page = case.page()
            tools = page.tools_page
            tools._append_paths("inputs", [str(case.b)])
            tools.inputs.setCurrentRow(0)
            selected = tools.inputs.selectedItems()
            styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
            for light in (False, True):
                page.setStyleSheet(styles._capture_stylesheet(light))
                for busy in (False, True):
                    case.service._worker = Mock() if busy else None
                    tools.apply_snapshot(case.service.snapshot)
                    case.app.processEvents()
                    item = tools.inputs.item(1)
                    position = tools.inputs.visualItemRect(item).center()
                    labels = []
                    def choose(menu, *_):
                        labels.extend(action.text() for action in menu.actions())
                        self.assertTrue(menu.styleSheet())
                        return menu.actions()[0]
                    def menu_factory(parent, light):
                        menu = create_themed_menu(parent, light)
                        menu.exec = lambda *_: choose(menu)
                        return menu
                    with patch("modules.dialog_theme.create_themed_menu", menu_factory), patch(
                            "modules.platform_services.windows_shortcuts.select_file_in_explorer") as locate:
                        tools.inputs.customContextMenuRequested.emit(position)
                    self.assertEqual(labels, ["打开文件所在位置"])
                    locate.assert_called_once_with(Path(case.b))
                    self.assertEqual(tools.inputs.selectedItems(), selected)
                    self.assertEqual(tools.inputs.item(1).data(Qt.UserRole), str(case.b))
            with patch("modules.dialog_theme.create_themed_menu", menu_factory), patch(
                    "modules.platform_services.windows_shortcuts.select_file_in_explorer", side_effect=FileNotFoundError("missing")), \
                    patch("modules.main_pages.packet_capture.crack.wordlist_tools_page.MessageDialog") as dialog:
                tools.inputs.customContextMenuRequested.emit(position)
            dialog.return_value.exec.assert_called_once()
        finally:
            case.service._worker = None
            case.tearDown()

    def test_double_height_and_eta_visible_in_both_themes(self):
        case = fixtures.WordlistToolsUiTests()
        case.setUpClass()
        case.setUp()
        try:
            page = case.page()
            tools = page.tools_page
            styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
            worker = Mock()
            case.service._worker = worker
            case.service._snapshot.update(state='running')
            case.service._running_title = '自动去重'
            for light in (False, True):
                page.setStyleSheet(styles._capture_stylesheet(light))
                page.resize(1200, 760)
                case.service._on_progress(worker, dict(phase='去重中', current=1, total=4,
                    detail='去重阶段剩余约 0 时 1 分 30 秒\n第 1/3 个文件；耗时 0 时 0 分 10 秒'))
                for _ in range(3):
                    case.app.processEvents()
                with self.subTest(light=light):
                    self.assertGreaterEqual(tools.status_scroll.height(), 136)
                    self.assertEqual(tools.progress.height(), 20)
                    self.assertIn('剩余约 0 时 1 分 30 秒', tools.status.text())
                    self.assertEqual(tools.status_scroll.verticalScrollBar().maximum(), 0)
                    self.assertFalse(tools.grab().isNull())
        finally:
            case.service._worker = None
            case.tearDown()


if __name__ == '__main__':
    unittest.main()
