"""npm process identity, scoped termination and cleanup dialog regressions."""
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout
from modules.platform_services import cleanup_npm as npm
from modules.platform_services import cleanup_processes as processes

APP = QApplication.instance() or QApplication([])
IDENTITY = dict(image=r"c:\node\node.exe", created=123, digest="hash", npm=True)
TARGET = dict(pid="1234", name="node.exe", npm_identity=IDENTITY)


class NpmIdentityTests(unittest.TestCase):
    def test_only_canonical_cli_entry_matches(self):
        for entry in ("npm-cli.js", "npx-cli.js"):
            self.assertTrue(npm.is_npm_entry(r"C:\node\node.exe", [
                "node", rf"C:\node\node_modules\npm\bin\{entry}", "install"]))
        for image, args in [
            ("node.exe", ["node", r"C:\codex\server.js", "npm-cli.js"]),
            ("node.exe", ["node", "node_modules/npm/bin/npm-cli.js"]),
            ("node.exe", ["node", r"C:\user\npm-cli.js"]),
            ("python.exe", ["python", r"C:\node\node_modules\npm\bin\npm-cli.js"]),
            ("node.exe", ["node"]),
        ]:
            self.assertFalse(npm.is_npm_entry(image, args))

    def test_unrelated_node_ignored_unknown_retained_and_npm_captured(self):
        rows = [dict(pid=str(pid), name="node.exe") for pid in (1, 2, 3)]
        rows.append(dict(pid="4", name="Signal.exe"))
        with patch("modules.platform_services.process_service.list_processes_by_names", return_value=rows), \
             patch.object(npm, "inspect_node", side_effect=[dict(IDENTITY, npm=False), OSError(5, "denied"), IDENTITY]):
            result = npm.cleanup_processes_for_names({"node.exe", "signal.exe"})
        self.assertEqual([p["pid"] for p in result], ["2", "3", "4"])
        self.assertTrue(result[0]["npm_unknown"])
        self.assertEqual(result[1]["npm_identity"], IDENTITY)

    def test_stop_uses_only_confirmed_pid_and_identity(self):
        with patch.object(processes, "_terminate_verified") as terminate, \
             patch.object(processes, "_is_alive", return_value=False), \
             patch.object(processes, "list_processes_by_names") as enumerate_processes:
            result = npm.stop_confirmed_npm([TARGET], threading.Event())
        self.assertEqual(result, dict(remaining=[], failures=[], diagnostics=[]))
        self.assertEqual(terminate.call_args.args[:2], (1234, "node.exe"))
        self.assertEqual(terminate.call_args.kwargs["identity"], IDENTITY)
        enumerate_processes.assert_not_called()

    def test_cancel_and_unconfirmed_never_close(self):
        cancelled = threading.Event()
        cancelled.set()
        with patch.object(processes, "_terminate_verified") as terminate:
            with self.assertRaises(InterruptedError):
                npm.stop_confirmed_npm([TARGET], cancelled)
            with self.assertRaises(ValueError):
                npm.stop_confirmed_npm([dict(TARGET, npm_identity=dict(IDENTITY, npm=False))], threading.Event())
            terminate.assert_not_called()

    def test_pid_reuse_refused_before_termination(self):
        api = MagicMock()
        api.OpenProcess.return_value = 99
        api.ProcessIdToSessionId.return_value = 1
        def image(handle, flags, buffer, length):
            buffer.value = IDENTITY["image"]
            return 1
        api.QueryFullProcessImageNameW.side_effect = image
        with patch.object(processes, "_api", return_value=api), \
             patch.object(processes, "_handle_alive", return_value=True), \
             patch.object(npm, "read_handle_identity", return_value=dict(IDENTITY, created=456)):
            with self.assertRaises(ValueError):
                processes._terminate_verified(1234, "node.exe", 10, identity=IDENTITY)
        api.TerminateProcess.assert_not_called()
        api.CloseHandle.assert_called_once_with(99)

    def test_native_identity_and_close_only_own_child(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node unavailable")
        with tempfile.TemporaryDirectory(prefix="winbox-npm-test-") as directory:
            script = Path(directory)/"node_modules/npm/bin/npm-cli.js"
            script.parent.mkdir(parents=True)
            script.write_text("setTimeout(() => {}, 20000);", encoding="utf-8")
            child = subprocess.Popen([node, str(script)], creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                identity = npm.inspect_node(child.pid)
                self.assertTrue(identity["npm"])
                self.assertEqual(identity, npm.inspect_node(child.pid))
                self.assertNotIn("commandline", identity)
                processes._terminate_verified(child.pid, "node.exe", 2000, identity=identity)
                child.wait(timeout=3)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=3)


class NpmDialogTests(unittest.TestCase):
    def wait_idle(self, controller):
        deadline = time.monotonic()+4
        while controller.active and time.monotonic() < deadline:
            APP.processEvents()
            time.sleep(0.01)
        APP.processEvents()
        self.assertFalse(controller.active)

    def test_force_skip_cancel_and_unknown_node_wording(self):
        from modules.cleanup_services.controller import CleanupController
        from modules.main_pages.system_cleanup_page import SystemCleanupPage
        for known, choice in ((True, 0), (True, 1), (True, 2), (False, 0)):
            with self.subTest(known=known, choice=choice):
                scans = []
                class Engine:
                    complete = False
                    def scan(self, cancel, report):
                        scans.append(True)
                        return {}
                    def close(self):
                        pass
                controller = CleanupController(engine_factory=Engine)
                page = SystemCleanupPage(controller=controller)
                page.select_all(False)
                page.table.items["npm"].setCheckState(0, Qt.Checked)
                dialog = QDialog(page)
                dialog.button_layout = QHBoxLayout(dialog)
                dialog.exec = MagicMock(return_value=choice)
                try:
                    with patch("modules.platform_services.process_service.list_processes_by_names",
                               return_value=[dict(pid="1234", name="node.exe")]), \
                         patch.object(npm, "inspect_node", side_effect=None if known else OSError(5, "denied"),
                                      return_value=IDENTITY), \
                         patch("modules.main_pages.system_cleanup_page.ConfirmDialog", return_value=dialog) as prompt, \
                         patch.object(npm, "stop_confirmed_npm", return_value=dict(remaining=[], failures=[])) as stop, \
                         patch.object(processes, "stop_confirmed_software") as generic:
                        page.start_scan()
                        self.wait_idle(controller)
                        yes = prompt.call_args.kwargs["yes_text"]
                        text = prompt.call_args.args[1]
                        if known:
                            self.assertEqual(yes, "\u5f3a\u5236\u5173\u95ed\u5e76\u91cd\u65b0\u626b\u63cf")
                            self.assertIn("PID 1234", text)
                            self.assertIn("\u4e2d\u65ad", text)
                        else:
                            self.assertEqual(yes, "\u7ee7\u7eed\u5e76\u8df3\u8fc7")
                            self.assertNotIn("\u786e\u8ba4\u540e\u5173\u95ed", text)
                        self.assertEqual(len(scans), int(known and choice != 0))
                        self.assertEqual(stop.call_count, int(known and choice == 1))
                        if stop.called:
                            self.assertEqual(stop.call_args.args[0], [TARGET])
                        generic.assert_not_called()
                finally:
                    controller.dispose()
                    page.close()
                    page.deleteLater()


if __name__ == "__main__":
    unittest.main()
