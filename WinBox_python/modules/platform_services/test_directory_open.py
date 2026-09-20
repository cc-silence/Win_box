"""真实异步子进程验证；成功分支替换 Explorer 启动语句，不打开桌面窗口。"""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QProcess, QTimer

from . import directory_open as opening


class DirectoryOpenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def run_request(self, paths, script=None, timeout=None):
        loop = QEventLoop()
        guard = QTimer()
        guard.setSingleShot(True)
        guard.timeout.connect(loop.quit)
        values = []
        alive = []
        request = opening.DirectoryOpenRequest(paths)
        request.completed.connect(lambda *args: (values.append(args), loop.quit()))
        if timeout is not None:
            request.timer.setInterval(timeout)
        with patch.object(opening, "_SCRIPT", opening._SCRIPT if script is None else script):
            request.start()
        QTimer.singleShot(1, lambda: alive.append(True))
        guard.start(18000)
        loop.exec()
        guard.stop()
        if not values:
            request.cancel()
            request.process.waitForFinished(3000)
        self.assertTrue(values, "No terminal response within test deadline")
        self.assertTrue(alive, "GUI event loop did not respond")
        return values

    def test_real_probe_falls_back_without_creating_missing_checkpoint(self):
        # 保留实际 PowerShell 路径解析及 JSON 返回，仅禁止测试真的打开 Explorer。
        script = "\n".join(line for line in opening._SCRIPT.splitlines()
                           if "Start-Process -FilePath" not in line)
        with tempfile.TemporaryDirectory() as folder:
            missing = str(Path(folder) / "missing")
            values = self.run_request([missing, folder], script)
            self.assertEqual(values, [(folder, "")])
            self.assertFalse(Path(missing).exists())

    def test_missing_directory_reports_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = str(Path(folder) / "missing")
            values = self.run_request([missing])
            self.assertEqual(values[0][0], "")
            self.assertIn("Windows", values[0][1])
            self.assertFalse(Path(missing).exists())

    def test_slow_probe_times_out_without_blocking_gui(self):
        with tempfile.TemporaryDirectory() as folder:
            values = self.run_request([folder], "Start-Sleep -Seconds 30", timeout=100)
            self.assertEqual(values[0][0], "")
            self.assertIn("超时", values[0][1])

    def test_failed_start_reports_once(self):
        request = opening.DirectoryOpenRequest([r"C:\existing"])
        values = []
        request.completed.connect(lambda *args: values.append(args))
        request._error(QProcess.FailedToStart)
        request._error(QProcess.FailedToStart)
        self.assertEqual(len(values), 1)

    def test_cancel_before_start_does_not_launch_any_process(self):
        request = opening.DirectoryOpenRequest([r"C:\existing"])
        values = []
        request.completed.connect(lambda *args: values.append(args))
        with patch.object(request.process, "start") as start:
            request.cancel()
            request.start()
        start.assert_not_called()
        self.assertEqual(len(values), 1)


if __name__ == "__main__":
    unittest.main()
