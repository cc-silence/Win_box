"""Directory opening follows task lifecycle without changing checkpoint data."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal

from modules.crack_services.wordlist_tools_service import WordlistToolsService
from .wordlist_tools_page import WordlistToolsPage


class WordlistDirectoryOpenTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root / (".wordlist-resume-" + "a" * 32)
        self.owner = QObject()
        self.service = WordlistToolsService(self.owner)
        self.service._preferences = self.service.normalize_preferences({
            "output_dir": str(self.root), "resume_dir": str(self.stage)})

    def test_preparing_opens_output_without_creating_checkpoint(self):
        self.service._snapshot["state"] = "running"
        self.assertEqual(Path(self.service.directory_for_open()), self.root)
        self.assertFalse(self.stage.exists())
        self.assertTrue(self.service.has_resume)

    def test_running_and_paused_open_existing_checkpoint(self):
        self.stage.mkdir()
        for state in ("running", "paused", "failed"):
            with self.subTest(state=state):
                self.service._snapshot["state"] = state
                self.assertEqual(Path(self.service.directory_for_open()), self.stage)

    def test_cleanup_transition_resolves_again_at_click(self):
        self.stage.mkdir()
        self.assertEqual(Path(self.service.working_directory), self.stage)
        self.stage.rmdir()
        self.assertEqual(Path(self.service.directory_for_open()), self.root)
        self.assertFalse(self.stage.exists())

    def test_published_result_wins_even_before_resume_reference_cleared(self):
        result = self.root / "wordlist-result"
        result.mkdir()
        self.stage.mkdir()
        self.service._snapshot["result"] = {"output_dir": str(result)}
        self.assertEqual(Path(self.service.working_directory), result)
        self.assertEqual(Path(self.service.directory_for_open()), result)
        result.rmdir()
        with self.assertRaises(FileNotFoundError):
            self.service.directory_for_open()

    def test_missing_output_is_reported_without_creating_directories(self):
        output = self.root / "missing"
        self.service._preferences.update(output_dir=str(output), resume_dir=str(output / self.stage.name))
        with self.assertRaises(FileNotFoundError):
            self.service.directory_for_open()
        self.assertFalse(output.exists())

    def test_button_opens_fallback_and_distinguishes_shell_failure(self):
        page = SimpleNamespace(service=self.service, window=lambda: None)
        module = "modules.main_pages.packet_capture.crack.wordlist_tools_page."
        with patch.object(self.service, "open_directory_async", return_value=True) as opened, \
                patch(module + "MessageDialog") as dialog:
            WordlistToolsPage._open_result(page)
            opened.assert_called_once_with()
            dialog.assert_not_called()
            WordlistToolsPage._directory_opened(page, "", "Windows open failed")
            self.assertIn("Windows", dialog.call_args.args[1])
            dialog.return_value.exec.assert_called_once()

    def test_async_request_never_stats_on_gui_and_does_not_take_task_slot(self):
        class Request(QObject):
            completed = Signal(str, str)
            def __init__(self, candidates, parent):
                super().__init__(parent)
                self.candidates = candidates
                self.started = self.cancelled = False
            def start(self):
                self.started = True
            def cancel(self):
                self.cancelled = True
                self.completed.emit("", "cancelled")

        notices = []
        self.service.directoryOpened.connect(lambda *args: notices.append(args))
        with patch("modules.platform_services.directory_open.DirectoryOpenRequest", Request), \
                patch.object(Path, "is_dir", side_effect=AssertionError("GUI disk access")):
            self.assertTrue(self.service.open_directory_async())
            request = self.service._directory_request
            self.assertTrue(request.started)
            self.assertEqual(list(map(Path, request.candidates)), [self.stage, self.root])
            self.assertIsNone(self.service._worker)
            self.assertFalse(self.service.open_directory_async())
            request.completed.emit(str(self.root), "")
            self.assertFalse(self.service.directory_open_active)
            self.assertEqual(notices, [(str(self.root), "")])
            self.assertTrue(self.service.open_directory_async())
            request = self.service._directory_request
            self.service.shutdown()
            self.assertTrue(request.cancelled)
            self.assertFalse(self.service.directory_open_active)
            self.assertEqual(len(notices), 1)


if __name__ == "__main__":
    unittest.main()
