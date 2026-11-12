import tempfile
import unittest
from pathlib import Path

from modules.config_manager import DownloadConfigManager, USER_DOWNLOADS_TOKEN, USER_DESKTOP_TOKEN, WINBOX_DOWNLOAD_DIR_NAME


class DownloadDefaultMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "download.ini"
        self.manager = DownloadConfigManager(self.path)

    def write_path(self, value):
        self.path.write_text("[download]\ndownload_dir = " + value + "\n", encoding="utf-8")

    def test_old_default_moves_once_then_user_can_choose_it_again(self):
        old = USER_DOWNLOADS_TOKEN + "\\" + WINBOX_DOWNLOAD_DIR_NAME
        self.write_path(old)
        result = self.manager.load()
        self.assertEqual(result.get("download", "download_dir"), USER_DESKTOP_TOKEN + "\\" + WINBOX_DOWNLOAD_DIR_NAME)
        result.set("download", "download_dir", old)
        self.manager.save(result)
        self.assertEqual(self.manager.load().get("download", "download_dir"), old)

    def test_old_absolute_default_moves(self):
        self.write_path(str(Path.home() / "Downloads" / WINBOX_DOWNLOAD_DIR_NAME))
        self.assertEqual(self.manager.load().get("download", "download_dir"), USER_DESKTOP_TOKEN + "\\" + WINBOX_DOWNLOAD_DIR_NAME)

    def test_custom_paths_are_preserved(self):
        for value in ("D:\\custom\\" + WINBOX_DOWNLOAD_DIR_NAME, USER_DOWNLOADS_TOKEN + "\\special\\" + WINBOX_DOWNLOAD_DIR_NAME):
            with self.subTest(value=value):
                self.write_path(value)
                self.assertEqual(self.manager.load().get("download", "download_dir"), value)

    def test_read_only_load_does_not_migrate_or_write(self):
        old = USER_DOWNLOADS_TOKEN + "\\" + WINBOX_DOWNLOAD_DIR_NAME
        self.write_path(old)
        before = self.path.read_bytes()
        self.assertEqual(self.manager.load(migrate=False).get("download", "download_dir"), old)
        self.assertEqual(self.path.read_bytes(), before)

    def test_new_default_remains_unchanged(self):
        self.assertEqual(self.manager.load().get("download", "download_dir"), USER_DESKTOP_TOKEN + "\\" + WINBOX_DOWNLOAD_DIR_NAME)


if __name__ == "__main__":
    unittest.main()
