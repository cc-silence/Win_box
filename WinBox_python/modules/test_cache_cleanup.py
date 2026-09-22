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
from modules.crack_services.cache_cleanup import cleanup_removed_targets, cleanup_dictionary_cache
from modules.crack_services.models import CrackTarget, TargetGroup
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
        workdir = patch("modules.config_manager.CRACK_WORK_DIR", self.work)
        workdir.start()
        self.addCleanup(workdir.stop)

    def wait(self, predicate):
        deadline = time.monotonic() + 5
        while predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.002)
        self.assertFalse(predicate(), "maintenance did not finish within five seconds")

    def target(self):
        folder = self.work / ("import-" + "a" * 32)
        folder.mkdir()
        path = folder / "target-001-0001.22000"
        path.write_bytes(b"synthetic")
        (folder / "target-001.22000").write_bytes(b"intermediate")
        source = self.root / "original.cap"
        source.write_bytes(b"original")
        result = self.root / "result.txt"
        result.write_bytes(b"result")
        identity = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:20]
        for suffix in ("", "-1", "-21"):
            session = self.work / ("session-" + identity + suffix)
            session.mkdir()
            for name in ("hashcat.potfile", "cpu.json", "job.restore", "exhausted.json"):
                (session / name).write_bytes(b"cache")
        sibling = self.work / ("session-" + identity + "a")
        sibling.mkdir()
        return CrackTarget(hash_file=str(path), source=str(source), result_file=str(result))

    def test_removed_target_all_attempts_not_source_result_or_similar_prefix(self):
        target = self.target()
        cleanup_removed_targets(self.work, (target,), (), self.cancel, self.warn)
        self.assertFalse(Path(target.hash_file).exists())
        self.assertFalse(Path(target.hash_file).parent.exists())
        self.assertEqual(Path(target.source).read_bytes(), b"original")
        self.assertEqual(Path(target.result_file).read_bytes(), b"result")
        self.assertEqual(len(list(self.work.glob("session-*"))), 1)

    def test_shared_hash_retains_input_and_all_sessions(self):
        target = self.target()
        shared = replace(target, target_id="shared")
        cleanup_removed_targets(self.work, (target,), (shared,), self.cancel, self.warn)
        self.assertTrue(Path(target.hash_file).exists())
        self.assertEqual(len(list(self.work.glob("session-*"))), 4)

    def test_result_saved_inside_session_is_never_deleted(self):
        target = self.target()
        identity = hashlib.sha256(str(Path(target.hash_file).resolve()).encode()).hexdigest()[:20]
        result = self.work / ("session-" + identity) / "result.txt"
        result.write_bytes(b"user result")
        target = replace(target, result_file=str(result))
        cleanup_removed_targets(self.work, (target,), (), self.cancel, self.warn)
        self.assertEqual(result.read_bytes(), b"user result")
        self.warn.assert_called()

    def test_original_input_inside_generated_folder_is_retained(self):
        target = self.target()
        target = replace(target, source=target.hash_file)
        cleanup_removed_targets(self.work, (target,), (), self.cancel, self.warn)
        self.assertTrue(Path(target.hash_file).exists())

    def test_external_and_traversal_input_retained(self):
        external = self.root / "external.22000"
        external.write_bytes(b"user")
        cleanup_removed_targets(self.work, (CrackTarget(hash_file=str(external)),), (), self.cancel, self.warn)
        self.assertEqual(external.read_bytes(), b"user")
        with self.assertRaises(ValueError):
            checked_path(self.work, self.work / ".." / "external.22000")

    def test_reparse_boundary_and_changed_file_refused(self):
        path = self.work / "file"
        path.write_bytes(b"old")
        entries = inventory(self.work, path)
        path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            delete_inventory(self.work, entries)
        real = Path.lstat
        def stamp(p):
            value = real(p)
            if p == self.work:
                return SimpleNamespace(st_mode=value.st_mode, st_file_attributes=0x400)
            return value
        with patch.object(Path, "lstat", stamp):
            with self.assertRaises(ValueError):
                inventory(self.work, path)
        self.assertTrue(path.exists())

    def dictionary(self):
        source = [str(self.root / "old.zip"), 100, 1000]
        key = hashlib.sha256(repr(source).encode()).hexdigest()
        folder = self.work / "dictionary-cache" / key
        folder.mkdir(parents=True)
        path = folder / "dictionary.txt"
        path.write_bytes(b"synthetic")
        info = path.stat()
        (folder / "manifest.json").write_text(json.dumps({"source": source,
            "files": [[path.name, info.st_size, info.st_mtime_ns]]}), encoding="utf-8")
        return folder, path

    def test_dictionary_owned_manifest_only(self):
        folder, path = self.dictionary()
        cleanup_dictionary_cache(folder.parent, (), self.cancel, self.warn)
        self.assertFalse(folder.exists())
        self.assertTrue(self.work.exists())

    def test_dictionary_reference_and_unknown_file_protect(self):
        folder, path = self.dictionary()
        cleanup_dictionary_cache(folder.parent, (path,), self.cancel, self.warn)
        self.assertTrue(path.exists())
        extra = folder / "user.txt"
        extra.write_bytes(b"user")
        cleanup_dictionary_cache(folder.parent, (), self.cancel, self.warn)
        self.assertTrue(extra.exists())
        self.assertTrue(path.exists())

    def test_abandoned_dictionary_prepare_removed_but_unknown_folder_retained(self):
        root = self.work / "dictionary-cache"
        partial = root / (".prepare-" + "f" * 32)
        partial.mkdir(parents=True)
        (partial / "partial.txt").write_bytes(b"unfinished")
        unknown = root / ".prepare-user"
        unknown.mkdir()
        (unknown / "keep.txt").write_bytes(b"user")
        cleanup_dictionary_cache(root, (), self.cancel, self.warn)
        self.assertFalse(partial.exists())
        self.assertEqual((unknown / "keep.txt").read_bytes(), b"user")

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

    def test_cancelled_inventory_deletes_nothing(self):
        target = self.target()
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            cleanup_removed_targets(self.work, (target,), (), self.cancel, self.warn)
        self.assertTrue(Path(target.hash_file).exists())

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

    def test_service_atomic_save_failure_does_not_schedule_or_delete(self):
        from modules.crack_services.crack_service import CrackService
        service = CrackService()
        target = self.target()
        service.snapshot = replace(service.snapshot, targets=(target,))
        service._persist_targets = Mock(return_value=False)
        self.assertEqual(service.remove_targets((target.target_id,)), 0)
        self.assertFalse(service.cache_maintenance.active)
        self.assertTrue(Path(target.hash_file).exists())
        service.deleteLater()

    def test_service_group_commit_schedules_and_shutdown_waits(self):
        from modules.crack_services.crack_service import CrackService
        service = CrackService()
        target = replace(self.target(), group_id="group")
        service.snapshot = replace(service.snapshot, targets=(target,), groups=(TargetGroup("group", "fixture"),))
        self.assertTrue(service.delete_group("group"))
        self.assertTrue(service.has_activity)
        self.assertFalse(service.prepare_import_async([], {}))
        service.shutdown()
        self.wait(lambda: service.has_activity)
        self.assertFalse(Path(target.hash_file).exists())
        self.assertEqual(service.snapshot.targets, ())
        service.deleteLater()

    def test_consecutive_group_deletions_queue_one_after_another(self):
        from modules.crack_services.crack_service import CrackService
        service = CrackService()
        first = replace(self.target(), group_id="first")
        second_path = Path(first.hash_file).parent / "target-002-0001.22000"
        second_path.write_bytes(b"second")
        second = CrackTarget(hash_file=str(second_path), source=first.source, group_id="second")
        service.snapshot = replace(service.snapshot, targets=(first, second),
                                   groups=(TargetGroup("first", "First"), TargetGroup("second", "Second")))
        release = Event()
        try:
            service.cache_maintenance.start(lambda _cancel: release.wait(2))
            self.assertTrue(service.delete_groups(("first",)),
                            (service.target_cleanup_only, service.snapshot.task_state, service.is_busy, service._state_error))
            self.assertTrue(service.delete_groups(("second",)))
            self.assertFalse(service.snapshot.groups)
            self.assertFalse(service.snapshot.targets)
            self.assertTrue(service.cache_maintenance.active)
            release.set()
            self.wait(lambda: service.has_activity)
            self.assertFalse(Path(first.hash_file).exists())
            self.assertFalse(second_path.exists())
            self.assertTrue(Path(first.source).exists())
        finally:
            release.set()
            service.shutdown()
            self.wait(lambda: service.has_activity)
            service.deleteLater()

    def test_import_during_cleanup_runs_automatically_after_queue(self):
        from modules.crack_services.crack_service import CrackService
        service = CrackService()
        source = self.root / "new.hc22000"
        source.write_text("WPA*01*" + "12" * 16 + "*021122334455*0266778899aa*74657374***\n", encoding="ascii")
        service.importPrepared.connect(lambda prepared: service.finish_import_preparation(prepared))
        release = Event()
        try:
            service.cache_maintenance.start(lambda _cancel: release.wait(2))
            self.assertTrue(service.prepare_import_async((str(source),), {}))
            self.assertIsNone(service._background_job)
            self.assertFalse(service.snapshot.targets)
            release.set()
            self.wait(lambda: service.has_activity)
            self.assertEqual(len(service.snapshot.targets), 1)
            self.assertFalse(service._deferred_imports)
        finally:
            release.set()
            service.shutdown()
            self.wait(lambda: service.has_activity)
            service.deleteLater()

    def test_deferred_import_continues_after_failed_or_cancelled_job(self):
        from modules.crack_services.crack_service import CrackService
        source = self.root / "queued.hc22000"
        source.write_text("WPA*01*" + "12" * 16 + "*021122334455*0266778899aa*74657374***\n", encoding="ascii")
        for kind, cancelled in (("intake", False), ("intake", True), ("import", False), ("import", True)):
            with self.subTest(kind=kind, cancelled=cancelled):
                service = CrackService()
                service.importPrepared.connect(lambda prepared, s=service: s.finish_import_preparation(prepared))
                job = SimpleNamespace(kind=kind, cancel=Event(), error="injected failure", result=None)
                if cancelled:
                    job.cancel.set()
                service._background_job = job
                service._pending_import = {}
                service._deferred_imports.append(((str(source),), {}, ""))
                try:
                    service._on_background_done(job)
                    self.wait(lambda: service.has_activity)
                    self.assertEqual(len(service.snapshot.targets), 1)
                    self.assertFalse(service._deferred_imports)
                finally:
                    service.shutdown()
                    self.wait(lambda: service.has_activity)
                    service.deleteLater()

    def test_deferred_import_continues_after_confirmation_cancel(self):
        from modules.crack_services.crack_service import CrackService
        service = CrackService()
        source = self.root / "queued.hc22000"
        source.write_text("WPA*01*" + "12" * 16 + "*021122334455*0266778899aa*74657374***\n", encoding="ascii")
        service.importPrepared.connect(lambda prepared: service.finish_import_preparation(prepared))
        prepared = object()
        service._pending_import = prepared
        service.snapshot = replace(service.snapshot, task_state="starting")
        service._deferred_imports.append(((str(source),), {}, ""))
        try:
            self.assertFalse(service.finish_import_preparation(prepared, accepted=False))
            self.wait(lambda: service.has_activity)
            self.assertEqual(len(service.snapshot.targets), 1)
            self.assertFalse(service._deferred_imports)
        finally:
            service.shutdown()
            self.wait(lambda: service.has_activity)
            service.deleteLater()

    def test_deferred_start_failures_do_not_recurse_or_stall_queue(self):
        from modules.crack_services.crack_service import CrackService
        service = CrackService()
        service._deferred_imports.extend([(("queued.cap",), {}, "")] * 3)
        with patch("modules.crack_services.crack_service.FolderIntakeJob.start",
                   side_effect=RuntimeError("injected start failure")) as start:
            service._resume_deferred_imports()
        self.assertEqual(start.call_count, 3)
        self.assertFalse(service.has_activity)
        self.assertFalse(service._deferred_imports)
        self.assertIsNone(service._pending_import)
        self.assertFalse(service._resuming_imports)
        service.shutdown()
        service.deleteLater()

    def test_shutdown_discards_deferred_import_without_starting_it(self):
        from modules.crack_services.crack_service import CrackService
        service = CrackService()
        service._deferred_imports.append(((str(self.root / "queued.cap"),), {}, ""))
        with patch.object(service, "prepare_import_async") as prepare:
            service.shutdown()
            service._on_maintenance_activity()
            prepare.assert_not_called()
        self.assertFalse(service._deferred_imports)
        service.deleteLater()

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

    def test_startup_hook_runs_once_and_protects_referenced_dictionary_cache(self):
        from modules.cache_maintenance import CacheMaintenance
        from modules.desktop_shell.resident_runtime import ResidentRuntime
        from modules.desktop_shell.startup_cache_cleanup import cleanup_startup_caches
        folder, path = self.dictionary()
        settings = self.root / "capture_settings.json"
        settings.write_text(json.dumps({"crack": {"dictionaries": [{"path": str(path)}]}}))
        maintenance = CacheMaintenance()
        runtime = SimpleNamespace(_cache_startup_started=False, cache_maintenance=maintenance,
                                  apply_settings=Mock(), has_features=lambda: True,
                                  show_main_window=Mock(), exit_application=Mock())
        with patch("modules.desktop_shell.startup_cache_cleanup.cleanup_startup_caches", wraps=cleanup_startup_caches) as cleanup, \
                patch("modules.desktop_shell.startup_cache_cleanup.startup_cache_roots",
                      return_value=(self.work, self.root / "WinBox/update-work")), \
                patch("modules.config_services.capture_settings_manager.CAPTURE_SETTINGS_FILE", settings):
            ResidentRuntime.start(runtime)
            ResidentRuntime.start(runtime)
            self.wait(lambda: maintenance.active)
            self.assertEqual(cleanup.call_count, 1)
        self.assertTrue(path.exists())
        maintenance.deleteLater()

    def test_startup_hook_protects_dictionary_cache_from_split_config(self):
        from modules.cache_maintenance import CacheMaintenance
        from modules.desktop_shell.resident_runtime import ResidentRuntime
        from modules.desktop_shell.startup_cache_cleanup import cleanup_startup_caches
        from modules.config_services import capture_settings_manager as manager_module
        from modules.config_services.capture_settings_manager import CaptureSettingsManager
        folder, path = self.dictionary()
        env = patch.dict(os.environ, {"WINBOX_USER_CONFIG_DIR": str(self.root / "appdata")})
        env.start()
        self.addCleanup(env.stop)
        mirror = patch.object(manager_module, "CAPTURE_MIRROR_DIR", self.root / "mirror")
        mirror.start()
        self.addCleanup(mirror.stop)
        # 旧单文件不存在：拆分模式下保护名单只能来自实时配置。
        manager = CaptureSettingsManager()
        settings = manager.load()
        settings["crack"]["dictionaries"] = [{"path": str(path), "enabled": True}]
        manager.save(settings)
        maintenance = CacheMaintenance()
        runtime = SimpleNamespace(_cache_startup_started=False, cache_maintenance=maintenance,
                                  apply_settings=Mock(), has_features=lambda: True,
                                  show_main_window=Mock(), exit_application=Mock())
        with patch("modules.desktop_shell.startup_cache_cleanup.cleanup_startup_caches", wraps=cleanup_startup_caches) as cleanup, \
                patch("modules.desktop_shell.startup_cache_cleanup.startup_cache_roots",
                      return_value=(self.work, self.root / "WinBox/update-work")):
            ResidentRuntime.start(runtime)
            self.wait(lambda: maintenance.active)
            self.assertEqual(cleanup.call_count, 1)
        self.assertTrue(path.exists())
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
                                  _crack_service=SimpleNamespace(has_activity=False),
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
