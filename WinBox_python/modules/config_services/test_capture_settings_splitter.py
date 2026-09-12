"""跑包分割尺寸标准化回归：合计过小的残留值回退默认，不吞掉用户拖拽。"""

import unittest

from modules.config_services.capture_settings_manager import CaptureSettingsManager


class SplitterSizeTests(unittest.TestCase):
    """校验 settings/info 分割尺寸的下限回退。"""

    def setUp(self):
        self.manager = CaptureSettingsManager()

    def _crack(self, **overrides):
        data = {"crack": dict(overrides)}
        return self.manager.normalize(data)["crack"]

    def test_settings_residue_sizes_fall_back_to_default(self):
        crack = self._crack(settings_splitter_sizes=[47, 47])
        self.assertEqual(crack["settings_splitter_sizes"], [825, 375])

    def test_settings_user_sizes_preserved(self):
        crack = self._crack(settings_splitter_sizes=[600, 300])
        self.assertEqual(crack["settings_splitter_sizes"], [600, 300])

    def test_settings_malformed_sizes_fall_back_to_default(self):
        crack = self._crack(settings_splitter_sizes=[900])
        self.assertEqual(crack["settings_splitter_sizes"], [825, 375])

    def test_info_residue_sizes_fall_back_to_default(self):
        crack = self._crack(info_splitter_sizes=[50, 50])
        self.assertEqual(crack["info_splitter_sizes"], [500, 110])

    def test_info_user_sizes_preserved(self):
        crack = self._crack(info_splitter_sizes=[429, 151])
        self.assertEqual(crack["info_splitter_sizes"], [429, 151])


if __name__ == "__main__":
    unittest.main()
