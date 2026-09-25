"""Isolated UI regressions for the live rest policy and intake hints."""
import unittest
from unittest.mock import Mock
from test_independence import IndependenceTests
from modules.crack_services.hash_import import supported_suffixes


class LiveUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        IndependenceTests.setUpClass()

    def setUp(self):
        self.fixture = IndependenceTests()
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()
        self.fixture.doCleanups()

    def test_panel_changes_reach_current_queue(self):
        service = self.fixture.service
        worker = Mock()
        service._worker = worker
        try:
            panel = self.fixture.window.page.crack_tab.work_page.tools.rest_panel
            panel.enabled.setChecked(True)
            worker.rest_schedule.update_settings.assert_called_with(True, 30, 5)
            panel.interval.setValue(42)
            worker.rest_schedule.update_settings.assert_called_with(True, 42, 5)
            panel.duration.setValue(7)
            worker.rest_schedule.update_settings.assert_called_with(True, 42, 7)
            panel.enabled.setChecked(False)
            worker.rest_schedule.update_settings.assert_called_with(False, 42, 7)
        finally:
            service._worker = None

    def test_startup_hint_matches_parser_and_describes_drop(self):
        text = self.fixture.window.page.crack_info_panel.info_box.toPlainText()
        for suffix in supported_suffixes():
            self.assertIn(suffix, text)
        self.assertIn(".pcapng-12", text)
        self.assertIn("\u62d6\u62fd", text)
        self.assertIn("\u6587\u4ef6\u5939", text)

    def test_dictionary_header_background_both_themes_all_scales(self):
        window = self.fixture.window
        tabs = window.page.crack_tab
        tabs.tabs.setCurrentIndex(tabs.TAB_KEYS.index("dictionary"))
        table = tabs.dictionary_page.dict_list
        for light, expected in ((False, "#1d2126"), (True, "#e9eff6")):
            window.light_theme = light
            for scale in (100, 125, 150, 175):
                with self.subTest(light=light, scale=scale):
                    window.set_appearance(scale, "default", "ask")
                    self.fixture.app.processEvents()
                    header = table.header()
                    image = header.viewport().grab().toImage()
                    ratio = image.devicePixelRatio()
                    for section in range(3):
                        x = header.sectionViewportPosition(section)
                        self.assertEqual(image.pixelColor(round(x * ratio), 0).name(), expected)
