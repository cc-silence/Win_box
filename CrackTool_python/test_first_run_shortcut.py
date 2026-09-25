"""First-run consent and shortcut command tests; never writes to the real desktop."""
import base64
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from modules.config_manager import ConfigManager
from modules.desktop_shell import first_run_shortcut as startup
from modules.platform_services.windows_shortcuts import desktop_shortcut_command


class ShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manager = ConfigManager(self.root / "settings.ini")
        self.window = SimpleNamespace(config_manager=self.manager)

    def test_only_fresh_user_gets_pending_and_choice_survives_restart(self):
        startup.prepare_shortcut_prompt(self.manager)
        self.assertEqual(self.manager.load().get("runtime", "desktop_shortcut_prompt"), "pending")
        config = self.manager.load()
        config.set("runtime", "desktop_shortcut_prompt", "declined")
        self.manager.save(config)
        startup.prepare_shortcut_prompt(self.manager)
        self.assertEqual(self.manager.load().get("runtime", "desktop_shortcut_prompt"), "declined")

    def test_existing_scale_configuration_is_not_treated_as_first_launch(self):
        self.manager.save(self.manager.load())
        startup.prepare_shortcut_prompt(self.manager)
        self.assertFalse(self.manager.load().has_option("runtime", "desktop_shortcut_prompt"))

    def test_decline_never_creates_shortcut_or_prompts_again(self):
        startup.prepare_shortcut_prompt(self.manager)
        with patch.object(startup, "ConfirmDialog") as dialog, patch.object(startup, "desktop_shortcut_command") as build:
            dialog.return_value.Accepted = 1
            dialog.return_value.exec.return_value = 0
            startup.offer_desktop_shortcut(self.window)
            startup.offer_desktop_shortcut(self.window)
            dialog.assert_called_once()
            build.assert_not_called()
        self.assertEqual(self.manager.load().get("runtime", "desktop_shortcut_prompt"), "declined")

    def test_consent_creates_and_existing_link_is_not_overwritten(self):
        startup.prepare_shortcut_prompt(self.manager)
        target = self.root / "app.lnk"
        with patch.object(startup, "ConfirmDialog") as ask, patch.object(startup, "desktop_shortcut_command", return_value=(target, ["fake"], self.root / "owned-temp.lnk")), patch.object(startup, "ShortcutProgressDialog") as progress:
            ask.return_value.Accepted = 1
            ask.return_value.exec.return_value = 1
            progress.return_value.Accepted = 1
            progress.return_value.error = ""
            def finished():
                target.write_bytes(b"synthetic-link")
                return 1
            progress.return_value.exec.side_effect = finished
            startup.offer_desktop_shortcut(self.window)
            progress.assert_called_once()
        config = self.manager.load()
        config.set("runtime", "desktop_shortcut_prompt", "pending")
        self.manager.save(config)
        with patch.object(startup, "ConfirmDialog") as ask, patch.object(startup, "desktop_shortcut_command", return_value=(target, ["fake"], self.root / "owned-temp.lnk")), patch.object(startup, "ShortcutProgressDialog") as progress, patch.object(startup, "MessageDialog"):
            ask.return_value.Accepted = ask.return_value.exec.return_value = 1
            startup.offer_desktop_shortcut(self.window)
            progress.assert_not_called()
        self.assertEqual(target.read_bytes(), b"synthetic-link")

    def test_command_uses_portable_exe_and_escapes_paths_without_executing(self):
        exe = self.root / "a'b.exe"
        exe.touch()
        link, command, staging = desktop_shortcut_command("WiKey", desktop=self.root, executable=exe, frozen=True)
        script = base64.b64decode(command[-1]).decode("utf-16le")
        self.assertIn("a''b.exe", script)
        self.assertIn("[System.IO.File]::Move($temp,$dest)", script)
        self.assertIn("Test-Path -LiteralPath $dest", script)
        self.assertIn("$s.IconLocation=", script)
        self.assertIn("Hidden", command)
        self.assertFalse(link.exists())

    def test_source_shortcut_launches_interpreter_with_main_argument(self):
        source = self.root / "source file.py"
        source.touch()
        _, command, _staging = desktop_shortcut_command("WiKey", desktop=self.root, source=source, frozen=False)
        script = base64.b64decode(command[-1]).decode("utf-16le")
        self.assertIn('source file.py"', script)
        self.assertIn("python", script.lower())

    def test_process_failure_and_timeout_settle_without_blocking(self):
        for args, timeout in ((["-c", "raise SystemExit(2)"], 15000),
                              (["-c", "import time; time.sleep(3)"], 80)):
            dialog = startup.ShortcutProgressDialog([sys.executable, *args], None)
            dialog.timeout.setInterval(timeout)
            self.assertEqual(dialog.exec(), dialog.Rejected)
            self.assertTrue(dialog.error)
            self.assertTrue(dialog._settled)
            self.assertEqual(dialog.process.state(), dialog.process.NotRunning)
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_real_windows_link_in_temporary_directory_only(self):
        link, command, staging = desktop_shortcut_command(
            "WiKey-test", desktop=self.root, executable=sys.executable, frozen=True)
        dialog = startup.ShortcutProgressDialog(command, None)
        try:
            self.assertEqual(dialog.exec(), dialog.Accepted, dialog.error)
            self.assertEqual(link.read_bytes()[:4], bytes.fromhex("4c000000"))
            self.assertFalse(staging.exists())
        finally:
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_process_success_and_missing_program(self):
        for command, accepted in (([sys.executable, "-c", "pass"], True),
                                  ([str(self.root / "missing.exe")], False)):
            dialog = startup.ShortcutProgressDialog(command, None)
            self.assertEqual(dialog.exec(), dialog.Accepted if accepted else dialog.Rejected)
            self.assertEqual(bool(dialog.error), not accepted)
            dialog.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
