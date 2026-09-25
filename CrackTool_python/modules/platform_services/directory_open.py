"""异步打开已有目录；磁盘探测和 Shell 调用隔离于有期限的 Windows 子进程。"""

import base64
import json
import os

from PySide6.QtCore import QObject, QProcess, QTimer, Signal


_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
$paths = ConvertFrom-Json ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__PATHS__')))
try {
    foreach ($candidate in $paths) {
        if ([IO.Directory]::Exists($candidate)) {
            Start-Process -FilePath ([IO.Path]::Combine($env:SystemRoot, 'explorer.exe')) -ArgumentList ('"' + $candidate + '"')
            [Console]::Write((ConvertTo-Json -Compress -InputObject @{path=$candidate}))
            exit 0
        }
    }
    throw 'Directory unavailable; check the disk, permissions and path.'
} catch {
    [Console]::Error.Write($_.Exception.Message)
    exit 1
}
'''


class DirectoryOpenRequest(QObject):
    """单次目录请求；不创建目录，不阻塞 GUI，超时仅终止自己启动的检查进程。"""

    completed = Signal(str, str)

    def __init__(self, candidates, parent=None):
        super().__init__(parent)
        self.candidates = tuple(dict.fromkeys(candidates))
        self.process = QProcess(self)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(15000)
        self.timer.timeout.connect(self._timeout)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        self._done = False
        self._failure = ""

    def start(self):
        """只进行词法验证和启动；存在性与资源管理器请求均留在子进程。"""
        if self._done:
            return
        if not self.candidates or any(not os.path.isabs(path) or any(c in path for c in '\x00\r\n"')
                                      for path in self.candidates):
            self._complete("", "目录路径无效，请检查输出目录。")
            return
        payload = base64.b64encode(json.dumps(self.candidates).encode("utf-8")).decode("ascii")
        script = base64.b64encode(_SCRIPT.replace("__PATHS__", payload).encode("utf-16-le")).decode("ascii")
        self.process.setProgram(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                            r"System32\WindowsPowerShell\v1.0\powershell.exe"))
        self.process.setArguments(["-NoProfile", "-NonInteractive", "-EncodedCommand", script])
        self.timer.start()
        self.process.start()

    def _timeout(self):
        self._failure = "打开目录超时；磁盘或资源管理器可能暂时无响应。去重任务未受影响，请稍后重试。"
        self.process.kill()

    def cancel(self):
        """应用退出时取消自己的检查，不停止用户的资源管理器或去重进程。"""
        self._failure = "目录打开已取消。"
        self.timer.stop()
        if self.process.state() != QProcess.NotRunning:
            self.process.kill()
        else:
            self._complete("", self._failure)

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self._complete("", "Windows 目录检查程序无法启动：" + self.process.errorString())

    def _finished(self, code, _status):
        error = self._failure
        path = ""
        if not error:
            try:
                if code:
                    raise ValueError(bytes(self.process.readAllStandardError()).decode("utf-8", "replace")[:2048])
                path = json.loads(bytes(self.process.readAllStandardOutput()).decode("utf-8-sig"))["path"]
                if path not in self.candidates:
                    raise ValueError("Unexpected directory response")
            except (ValueError, KeyError, TypeError) as exc:
                error = f"Windows 未能打开目录：{self.candidates[0]}。请检查目录、磁盘及资源管理器。\n{exc}"
        self._complete(path, error)

    def _complete(self, path, error):
        if self._done:
            return
        self._done = True
        self.timer.stop()
        self.completed.emit(path, error)
        self.deleteLater()
