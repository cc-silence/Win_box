"""Independent success notices and directory actions; synthetic completions only."""
from dataclasses import replace
import unittest
from unittest.mock import patch
from . import test_history_delivery as fixtures


class CompletionNotificationTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.HistoryDeliveryTests.setUpClass.__func__)
    restart = fixtures.HistoryDeliveryTests.restart
    setUp = fixtures.HistoryDeliveryTests.setUp
    tearDown = fixtures.HistoryDeliveryTests.tearDown

    def test_four_combinations_do_not_change_saved_password_or_history(self):
        notices, directories, summaries = [], [], []
        service = self.service
        service.passwordFound.connect(lambda *args: notices.append(args))
        service.resultDirectoryRequested.connect(directories.append)
        service.taskFinishedNotice.connect(lambda *args: summaries.append(args))
        for notify in (False, True):
            for directory in (False, True):
                with self.subTest(notify=notify, directory=directory):
                    notices.clear()
                    directories.clear()
                    summaries.clear()
                    options = {"notify_on_cracked": notify, "auto_open_dir": directory, "after_action": "none"}
                    service._last_options = dict(options)
                    service.update_preferences(options)
                    service.snapshot = replace(service.snapshot, targets=(self.target,), task_state="running")
                    with patch.object(service, "_write_password_file", return_value=str(self.root / "result.txt")):
                        service._on_target_done(dict(index=0, cracked=True, password="fixture-only"))
                    service._on_queue_done({"cracked": 1})
                    self.assertEqual(len(notices), int(notify))
                    self.assertEqual(len(directories), int(directory))
                    self.assertEqual(len(summaries), int(notify))
                    self.assertEqual(service._final_passwords[self.target.target_id], "fixture-only")
                    self.assertEqual(service.history.records[0]["final_password"], "fixture-only")
                    self.assertFalse(service._found_passwords)

    def test_live_toggle_suppresses_notice_without_changing_directory(self):
        service = self.service
        notices, directories = [], []
        service.passwordFound.connect(lambda *args: notices.append(args))
        service.resultDirectoryRequested.connect(directories.append)
        service._last_options = {"auto_open_dir": True, "notify_on_cracked": True}
        service.update_preferences({"auto_open_dir": True, "notify_on_cracked": False})
        with patch.object(service, "_write_password_file", return_value=str(self.root / "result.txt")):
            service._on_target_done(dict(index=0, cracked=True, password="fixture-only"))
        self.assertFalse(notices)
        self.assertEqual(len(directories), 1)

    def test_error_summary_is_not_hidden_by_success_notice_setting(self):
        notices = []
        self.service.taskFinishedNotice.connect(lambda *args: notices.append(args))
        self.service.update_preferences({"notify_on_cracked": False, "after_action": "none"})
        self.service._on_queue_done({"cracked": 1, "failed": 1})
        self.assertEqual(len(notices), 1)


if __name__ == "__main__":
    unittest.main()
