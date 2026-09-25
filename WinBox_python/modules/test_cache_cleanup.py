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
from modules.capture_services import local_cache_cleanup as captures
from modules.capture_services.openwrt import signal_package_feed as feed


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
        self.work = self.root / "AppData/Local/WinBox/crack-work"
        self.work.mkdir(parents=True)
        # 跑包工作根已迁到软件目录；测试沿用旧布局夹具时把新根指向同一临时目录。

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


    def test_capture_safe_only_pending_journal_process_unknown_active_retained(self):
        root = self.root / "capture-work"
        root.mkdir()
        folders = []
        for number in range(6):
            folder = root / f"{number:032x}"
            folder.mkdir()
            workspace = SimpleNamespace(local_dir=folder, session_id=folder.name)
            captures.register_session(workspace)
            if number != 5:
                captures.acknowledge_session(workspace, number != 4)
            if number == 1:
                (folder / "takeover-journal.json").write_text("{}")
            if number == 2:
                (folder / "owned-processes.json").write_text("[]")
            if number == 3:
                (folder / captures._MARKER).write_text("unknown")
            folders.append(folder)
        captures.cleanup_capture_caches((root,), self.cancel, self.warn)
        self.assertFalse(folders[0].exists())
        self.assertTrue(all(p.exists() for p in folders[1:]))
        with captures._lock:
            captures._active.discard(folders[5])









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



    def test_exit_hook_waits_for_services_then_cleans_before_quit(self):
        from modules.cache_maintenance import CacheMaintenance
        from modules.desktop_shell.resident_runtime import ResidentRuntime
        folder = self.root / "capture-work" / ("e" * 32)
        folder.mkdir(parents=True)
        workspace = SimpleNamespace(local_dir=folder, session_id=folder.name)
        captures.register_session(workspace)
        captures.acknowledge_session(workspace, True)
        maintenance = CacheMaintenance()
        runtime = SimpleNamespace(cache_maintenance=maintenance, _cache_exit_started=False,
                                  _capture_service=SimpleNamespace(is_busy=True),
                                  tray_controller=Mock(), main_window=None)
        maintenance.activityChanged.connect(lambda: ResidentRuntime._finish_exit(runtime))
        with patch.object(captures, "capture_cache_roots", return_value=(folder.parent,)), \
                patch("modules.desktop_shell.resident_runtime.QApplication") as application:
            ResidentRuntime._finish_exit(runtime)
            self.assertFalse(runtime._cache_exit_started)
            self.assertTrue(folder.exists())
            application.instance.return_value.quit.assert_not_called()
            runtime._capture_service.is_busy = False
            ResidentRuntime._finish_exit(runtime)
            self.assertTrue(maintenance.active)
            application.instance.return_value.quit.assert_not_called()
            self.wait(lambda: maintenance.active)
            self.assertFalse(folder.exists())
            application.instance.return_value.quit.assert_called_once()
        maintenance.deleteLater()

    def test_capture_shutdown_waits_for_registered_workers_before_stop(self):
        from modules.capture_services.capture_service import CaptureService
        service = CaptureService()
        service.windows_backend.stop = Mock()
        service.openwrt_backend.stop = Mock()
        service._openwrt_workers["fixture"] = (Mock(), Mock())
        service.shutdown()
        service.openwrt_backend.stop.assert_not_called()
        service._cleanup_openwrt_worker("fixture")
        self.wait(lambda: service.is_busy)
        service.openwrt_backend.stop.assert_called_once()
        service.deleteLater()

    def package_download(self, result, fail=False):
        profile = feed.DeviceProfile("23.05.5", "x86_64")
        payload = b"synthetic-ipk"
        package = feed.FeedPackage("lua", "1", "lua_1.ipk", hashlib.sha256(payload).hexdigest(), len(payload), "fixture")
        root = self.root / "offline-signal-pkgs"
        @feed.offline_cache_transaction(lambda value: value)
        def install():
            paths = feed.download_profile_packages(profile, set(), root,
                fetch=lambda *a, **k: payload, wanted=("lua",))
            self.assertTrue(paths[0].exists())
            if fail:
                raise RuntimeError("install failed")
            return result
        with patch.object(feed, "fetch_index", return_value={"lua": package}):
            if fail:
                with self.assertRaises(RuntimeError):
                    install()
            else:
                install()
        return root / profile.release / profile.package_arch / package.filename

    def test_offline_success_exact_cache_removed(self):
        other = self.root / "offline-signal-pkgs/23.05.5/x86_64/other.ipk"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"other")
        path = self.package_download(True)
        self.assertFalse(path.exists())
        self.assertEqual(other.read_bytes(), b"other")

    def test_offline_install_failure_retains_retry_file(self):
        self.assertTrue(self.package_download(False, fail=True).exists())

    def test_offline_postverify_failure_retains_retry_file(self):
        self.assertTrue(self.package_download(False).exists())

    def test_offline_multiple_verified_packages_remove_empty_layers_only_after_files(self):
        profile = feed.DeviceProfile("23.05.5", "x86_64")
        root = self.root / "offline-signal-pkgs"
        payloads = {name: name.encode() for name in ("lua", "libuci-lua")}
        packages = {name: feed.FeedPackage(name, "1", name + "_1.ipk",
                    hashlib.sha256(raw).hexdigest(), len(raw), name) for name, raw in payloads.items()}
        @feed.offline_cache_transaction(bool)
        def install(message):
            paths = feed.download_profile_packages(profile, set(), root,
                fetch=lambda url, **_kwargs: payloads[url], wanted=tuple(packages))
            self.assertEqual(len(paths), 2)
            self.assertTrue(all(path.exists() for path in paths))
            return True
        with patch.object(feed, "fetch_index", return_value=packages):
            install(self.warn)
        self.assertTrue(root.exists())
        self.assertFalse((root / profile.release).exists())
        self.warn.assert_not_called()

    def test_offline_transaction_conflict_does_not_enter_second_install(self):
        entered, release = Event(), Event()
        @feed.offline_cache_transaction(bool)
        def first():
            entered.set()
            release.wait(2)
            return False
        thread = Thread(target=first)
        thread.start()
        self.assertTrue(entered.wait(1))
        try:
            with self.assertRaises(RuntimeError):
                first()
        finally:
            release.set()
            thread.join(3)
        self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
