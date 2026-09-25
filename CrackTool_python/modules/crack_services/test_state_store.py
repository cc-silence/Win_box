"""状态存储回归；只使用临时文件，不访问用户配置或修改其权限。"""

import ctypes
import json
import os
import stat
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .state_store import CrackStateStore


class StateStoreTests(unittest.TestCase):
    """验证原子提交、真实 Windows 句柄冲突及跨实例读写互斥。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.manager = CaptureSettingsManager(Path(self.temp.name) / "settings.json")
        self.store = CrackStateStore(self.manager)
        self.record = {"hash_file": str(Path(self.temp.name) / "input.22000"), "target_id": "fixture", "group_id": ""}
        self.store.save([dict(self.record, status="pending")])

    def test_replace_failure_preserves_state_and_cleans_temp(self):
        previous = self.store.path.read_bytes()
        error = ctypes.WinError(5) if os.name == "nt" else PermissionError("access denied")
        with patch.object(Path, "replace", side_effect=error) as replace:
            with self.assertRaises(OSError) as caught:
                self.store.save([dict(self.record, status="failed")])
        self.assertIs(caught.exception.__cause__.__cause__, error)
        self.assertIn("无法仅凭此错误确定权限原因", str(caught.exception))
        self.assertNotIn("具有只读属性", str(caught.exception))
        self.assertEqual(replace.call_count, 2)
        self.assertEqual(self.store.path.read_bytes(), previous)
        self.assertEqual(list(self.store.path.parent.glob("*.tmp")), [])

    @unittest.skipUnless(os.name == "nt", "Windows file sharing semantics")
    def test_external_reader_blocks_replace_until_handle_closed(self):
        # Python 普通 open 不共享删除；即使文件可写也会阻止 Windows 替换。
        with self.store.path.open("rb") as reader:
            previous = reader.read()
            warning = self.store.save([dict(self.record, status="failed")])
            self.assertTrue(warning)
            self.assertTrue(self.store.recovery_path.exists())
            self.assertEqual(CrackStateStore(self.manager).load(), [dict(self.record, status="failed")])
        self.assertEqual(self.store.path.read_bytes(), previous)
        self.store.save([dict(self.record, status="failed")])
        self.assertFalse(self.store.recovery_path.exists())
        self.assertEqual(self.store.load(), [dict(self.record, status="failed")])

    def test_fsync_failure_preserves_previous_file(self):
        previous = self.store.path.read_bytes()
        with patch("modules.crack_services.atomic_json.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.store.save([])
        self.assertEqual(self.store.path.read_bytes(), previous)
        self.assertEqual(list(self.store.path.parent.glob("*.tmp")), [])

    @unittest.skipUnless(os.name == "nt", "Windows readonly attribute")
    def test_readonly_is_reported_without_changing_attribute(self):
        path = self.store.path
        previous = path.read_bytes()
        path.chmod(stat.S_IREAD)
        try:
            self.assertTrue(self.store.save([]))
            self.assertEqual(CrackStateStore(self.manager).load(), [])
            self.assertTrue(path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
            self.assertEqual(path.read_bytes(), previous)
            self.assertEqual(list(path.parent.glob("*.tmp")), [])
        finally:
            path.chmod(stat.S_IWRITE)
        self.store.save([])
        self.assertEqual(self.store.load(), [])

    def test_reader_handle_closes_before_other_instance_replaces(self):
        entered, release, saving, replacing = Event(), Event(), Event(), Event()
        original_replace = Path.replace

        def read(path, *args, **kwargs):
            with path.open("r", encoding="utf-8") as stream:
                entered.set()
                if not release.wait(3):
                    raise TimeoutError("test reader deadline")
                return stream.read()

        def replace(path, target):
            replacing.set()
            return original_replace(path, target)

        def save():
            saving.set()
            CrackStateStore(self.manager).save([])

        with ThreadPoolExecutor(max_workers=2) as pool:
            with patch.object(Path, "read_text", read), patch.object(Path, "replace", replace):
                reader = pool.submit(self.store.load)
                try:
                    self.assertTrue(entered.wait(2))
                    writer = pool.submit(save)
                    self.assertTrue(saving.wait(2))
                    self.assertFalse(replacing.wait(0.1))
                finally:
                    release.set()
                self.assertEqual(reader.result(timeout=3), [dict(self.record, status="pending")])
                writer.result(timeout=3)
        self.assertTrue(replacing.is_set())
        self.assertEqual(self.store.load(), [])

    def test_concurrent_saves_and_reads_across_store_instances(self):
        def work(index):
            store = CrackStateStore(self.manager)
            for serial in range(20):
                store.save([dict(self.record, writer=index, serial=serial)])
                record = store.load()[0]
                self.assertIn(record["writer"], range(4))
                self.assertIn(record["serial"], range(20))

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(work, index) for index in range(4)]
            for future in futures:
                # Eighty real durable commits include independent recovery generations.
                # This is a correctness/deadlock guard, not a disk throughput benchmark.
                future.result(timeout=40)
        self.assertEqual(list(self.store.path.parent.glob("*.tmp")), [])

    def test_invalid_state_is_not_overwritten_by_load(self):
        self.store.path.write_text('{"version": 2, "targets": []}', encoding="utf-8")
        self.store._snapshots.previous_path.write_bytes(b"broken-backup")
        self.assertEqual(self.store.load(), [dict(self.record, status="pending")])
        self.assertTrue(self.store.warning)
        self.assertIn('"version": 2', self.store.path.read_text(encoding="utf-8"))

    def test_previous_snapshot_survives_truncated_primary(self):
        original = self.store.load()
        latest = [dict(self.record, status="cracked", final_password="fixture-only")]
        self.store.save(latest)
        self.store.path.write_bytes(b'{"targets": [')
        restarted = CrackStateStore(self.manager)
        self.assertEqual(restarted.load(), latest)
        self.assertTrue(restarted.warning)
        restarted.save(original)
        self.assertTrue(list(self.store.path.parent.glob("*.corrupt-*.bak")))
        self.assertEqual(restarted.load(), original)

    def mirror_store(self):
        from types import SimpleNamespace
        mirror = Path(self.temp.name) / "mirror" / "state.json"
        manager = SimpleNamespace(crack_state_paths=lambda: (self.store.path, mirror),
                                  load=lambda: {"crack": {}})
        return CrackStateStore(manager), manager, mirror

    def test_broken_primary_still_loads_mirror(self):
        store, manager, mirror = self.mirror_store()
        data = [dict(self.record, status="cracked", final_password="fixture-only")]
        store.save(data)
        store.path.write_bytes(b"\x00" * 30)
        store._snapshots.previous_path.write_bytes(b"bad-old")
        recovered = CrackStateStore(manager)
        self.assertEqual(recovered.load(), data)
        self.assertTrue(recovered.warning)
        recovered.save(data)
        self.assertEqual(CrackStateStore(manager).load(), data)

    def test_newer_mirror_wins_over_stale_valid_primary(self):
        store, manager, mirror = self.mirror_store()
        store.save([self.record])
        stale = store.path.read_bytes()
        store.save([])
        store.path.write_bytes(stale)
        self.assertEqual(CrackStateStore(manager).load(), [])

    def test_mirror_uses_recovery_commit_not_stale_primary(self):
        store, manager, mirror = self.mirror_store()
        store.save([self.record])
        original = Path.replace
        def replace(path, target):
            if target == store.path:
                raise PermissionError("primary locked")
            return original(path, target)
        with patch.object(Path, "replace", replace):
            store.save([])
        self.assertEqual(json.loads(mirror.read_text(encoding="utf-8"))["targets"], [])

    def test_both_latest_slots_zeroed_restore_previous_without_empty_reset(self):
        store, manager, mirror = self.mirror_store()
        records = [dict(self.record, status="cracked", final_password="fixture-only")]
        store.save(records)
        store.save(records)
        store.path.write_bytes(b"\x00" * 30)
        mirror.write_bytes(b"\x00" * 30)
        recovered = CrackStateStore(manager)
        self.assertEqual(recovered.load(), records)
        self.assertTrue(recovered.warning)

    def test_mirror_failure_reports_degraded_backup(self):
        store, manager, mirror = self.mirror_store()
        with patch.object(store._mirror, "save", side_effect=OSError("disk full")):
            warning = store.save([self.record])
        self.assertIn("镜像同步失败", warning)
        self.assertEqual(store.load(), [self.record])

    def save_to_recovery(self, records):
        """仅模拟主文件替换失败，备用文件使用真实写入。"""
        original = Path.replace
        def replace(path, target):
            if target == self.store.path:
                raise PermissionError("synthetic primary lock")
            return original(path, target)
        with patch.object(Path, "replace", replace):
            self.store.save(records)

    def test_recovery_is_latest_bounded_and_preserves_password_and_history(self):
        old = self.store.path.read_bytes()
        for index in range(4):
            records = [dict(self.record, final_password="synthetic", completed_preset_ids=["p1"], serial=index)]
            self.save_to_recovery(records)
        self.assertEqual(self.store.path.read_bytes(), old)
        self.assertEqual(CrackStateStore(self.manager).load(), records)
        self.assertEqual(len(list(self.store.path.parent.glob("*.recovery.json"))), 1)
        self.assertEqual(list(self.store.path.parent.glob("*.tmp")), [])
        self.store.save(records)
        self.assertFalse(self.store.recovery_path.exists())
        self.assertEqual(CrackStateStore(self.manager).load(), records)

    def test_both_slots_failed_preserves_last_committed_recovery(self):
        self.save_to_recovery([])
        previous = self.store.recovery_path.read_bytes()
        with patch.object(Path, "replace", side_effect=PermissionError("both locked")):
            with self.assertRaises(OSError):
                self.store.save([self.record])
        self.assertEqual(self.store.recovery_path.read_bytes(), previous)
        self.assertEqual(CrackStateStore(self.manager).load(), [])

    def test_new_primary_wins_even_when_stale_recovery_cannot_be_deleted(self):
        self.save_to_recovery([])
        original = Path.unlink
        def unlink(path, *args, **kwargs):
            if path == self.store.recovery_path:
                raise PermissionError("old recovery held open")
            return original(path, *args, **kwargs)
        with patch.object(Path, "unlink", unlink):
            self.assertTrue(self.store.save([self.record]))
        self.assertTrue(self.store.recovery_path.exists())
        self.assertEqual(CrackStateStore(self.manager).load(), [self.record])

    def test_missing_or_corrupt_primary_recovers_valid_backup(self):
        self.save_to_recovery([])
        self.store.path.unlink()
        self.assertEqual(CrackStateStore(self.manager).load(), [])
        self.store.path.write_bytes(b"incomplete-json")
        recovered = CrackStateStore(self.manager)
        self.assertEqual(recovered.load(), [])
        self.assertTrue(recovered.warning)
        self.assertEqual(self.store.path.read_bytes(), b"incomplete-json")

    def test_revision_survives_restart_and_clock_rollback(self):
        self.save_to_recovery([])
        revision = json.loads(self.store.recovery_path.read_text(encoding="utf-8"))["revision"]
        restarted = CrackStateStore(self.manager)
        self.assertEqual(restarted.load(), [])
        with patch("modules.crack_services.atomic_json.time.time_ns", return_value=0):
            restarted.save([self.record])
        self.assertGreater(json.loads(self.store.path.read_text(encoding="utf-8"))["revision"], revision)
        self.assertEqual(restarted.load(), [self.record])


if __name__ == "__main__":
    unittest.main()
