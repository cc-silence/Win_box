"""缓存维护回归；所有删除只作用于临时合成目录，无网络或硬件调用。"""

import hashlib
import json
import os
import stat
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication
from modules.platform_services.owned_cache import checked_path, inventory, delete_inventory
from modules.update_services import update_workspace as updates


class CacheCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        home = patch.object(Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)
        env = patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.cancel = Event()
        self.warn = Mock()

    def wait(self, predicate):
        deadline = time.monotonic() + 5
        while predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.002)
        self.assertFalse(predicate(), "maintenance did not finish within five seconds")












    def test_update_old_recent_descendant_active_and_unknown(self):
        base = self.root / "WinBox/update-work"
        base.mkdir(parents=True)
        now = time.time()
        configs = []
        for name in ("old", "recent", "active"):
            config = {}
            folder = updates.ensure_update_workspace(config, name)
            (folder / "nested").mkdir()
            file = folder / "nested/output"
            file.write_bytes(b"cache")
            for path in (file, file.parent, folder):
                os.utime(path, (now - 16 * 86400, now - 16 * 86400))
            if name == "recent":
                os.utime(file, (now, now))
            if name != "active":
                updates.release_update_workspace(config)
            configs.append(config)
        unknown = base / "user-files"
        unknown.mkdir()
        updates.cleanup_stale_update_workspaces(base, self.cancel, now, self.warn)
        self.assertFalse(Path(configs[0]["workspace_dir"]).exists())
        self.assertTrue(Path(configs[1]["workspace_dir"]).exists())
        self.assertTrue(Path(configs[2]["workspace_dir"]).exists())
        self.assertTrue(unknown.exists())
        updates.release_update_workspace(configs[2])











    def test_worker_cancellation_real_thread_completion(self):
        from modules.cache_maintenance import CacheMaintenance
        maintenance = CacheMaintenance()
        entered = Event()
        def work(cancel):
            entered.set()
            if not cancel.wait(2):
                raise TimeoutError("test cancellation not delivered")
        self.assertTrue(maintenance.start(work))
        self.assertTrue(entered.wait(1))
        self.assertFalse(maintenance.start(work))
        thread = maintenance.thread
        maintenance.cancel()
        self.wait(lambda: maintenance.active)
        self.assertFalse(thread.isRunning())
        maintenance.deleteLater()












if __name__ == "__main__":
    unittest.main()
