"""Crash/corruption recovery tests using isolated synthetic records only."""
import json
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from .state_store import CrackStateStore
from .state_archive import StateArchive, digest


class ArchiveReadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.archive = StateArchive(Path(temporary.name) / "state.json", lambda data: data)
        self.archive.root.mkdir()
        self.path = self.archive.root / "small.json"
        self.raw = b'{"synthetic":true}'
        self.path.write_bytes(self.raw)

    def test_small_record_read_does_not_allocate_maximum_buffer(self):
        tracemalloc.start()
        try:
            value = self.archive._read(self.path, digest(self.raw))
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(value, {"synthetic": True})
        self.assertLess(peak, 1024 * 1024)

    def test_oversized_file_is_rejected(self):
        self.archive.MAX_BYTES = len(self.raw) - 1
        with self.assertRaisesRegex(ValueError, "size limit"):
            self.archive._read(self.path, digest(self.raw))

    def test_file_growth_or_truncation_is_rejected(self):
        for size in (len(self.raw) - 1, len(self.raw) + 1):
            with self.subTest(size=size), patch(
                    "os.fstat", return_value=SimpleNamespace(st_size=size)):
                with self.assertRaisesRegex(ValueError, "changed during read"):
                    self.archive._read(self.path, digest(self.raw))


class StateArchiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.primary, self.mirror = self.root / "user/state.json", self.root / "app/state.json"
        self.manager = SimpleNamespace(crack_state_paths=lambda: (self.primary, self.mirror),
                                       load=lambda: {"crack": {}})
        self.store = CrackStateStore(self.manager)
        self.rows = [{"target_id": identity, "group_id": "", "hash_file": f"{identity}.22000",
                      "status": "pending", "attempt": 0, "final_password": ""}
                     for identity in ("first", "second", "third")]
        self.store.save(self.rows, [])

    def corrupt_live_slots(self):
        for store in (self.store._snapshots, self.store._mirror):
            for path in (store.path, store.previous_path, store.recovery_path):
                if path and path.exists():
                    path.write_bytes(b"\x00" * 8192)

    def test_all_live_json_copies_zeroed_roster_and_results_survive(self):
        rows = [dict(self.rows[0], status="cracked", final_password="synthetic"),
                dict(self.rows[1], status="exhausted"), dict(self.rows[2], status="running")]
        self.store.save(rows, [])
        self.corrupt_live_slots()
        recovered = CrackStateStore(self.manager)
        self.assertEqual(recovered.load(), rows)
        self.assertTrue(recovered.warning)

    def test_progress_does_not_overwrite_cold_catalog_or_other_records(self):
        archives = self.store._archives
        catalogs = [{p.name: p.read_bytes() for p in a.root.glob("catalog-*")} for a in archives]
        objects = [set(p.name for p in (a.root / "objects").iterdir()) for a in archives]
        self.store.save([self.rows[0], self.rows[1], dict(self.rows[2], status="running")], [])
        for i, archive in enumerate(archives):
            self.assertEqual({p.name: p.read_bytes() for p in archive.root.glob("catalog-*")}, catalogs[i])
            self.assertEqual(len(set(p.name for p in (archive.root / "objects").iterdir()) - objects[i]), 1)

    def test_last_record_corruption_rolls_back_only_that_record(self):
        rows = [dict(self.rows[0], status="cracked", final_password="synthetic"),
                dict(self.rows[1], status="exhausted"), self.rows[2]]
        self.store.save(rows, [])
        newest = [rows[0], rows[1], dict(rows[2], status="running", note="new progress")]
        self.store.save(newest, [])
        for archive in self.store._archives:
            _, path, _ = archive._files("commit")[0]
            manifest = json.loads(path.read_text(encoding="utf-8"))
            (archive.root / "objects" / manifest["records"]["third"]).write_bytes(b"\x00" * 4096)
        self.corrupt_live_slots()
        self.assertEqual(CrackStateStore(self.manager).load(), rows)

    def test_live_valid_json_corruption_cannot_override_checked_archive(self):
        for path in (self.primary, self.mirror):
            data = json.loads(path.read_text(encoding="utf-8"))
            data["targets"][0]["status"] = "cracked"
            data["targets"][0]["final_password"] = "forged"
            data["revision"] += 100000000000
            path.write_text(json.dumps(data), encoding="utf-8")
        recovered = CrackStateStore(self.manager)
        self.assertEqual(recovered.load(), self.rows)
        self.assertTrue(recovered.warning)

    def test_valid_json_but_wrong_checksum_is_rejected(self):
        self.store.save([self.rows[0], self.rows[1], dict(self.rows[2], note="new")], [])
        for archive in self.store._archives:
            _, path, _ = archive._files("commit")[0]
            manifest = json.loads(path.read_text(encoding="utf-8"))
            obj = archive.root / "objects" / manifest["records"]["third"]
            obj.write_text(json.dumps(dict(self.rows[2], status="cracked", final_password="forged")),
                           encoding="utf-8")
        self.corrupt_live_slots()
        self.assertEqual(CrackStateStore(self.manager).load(), self.rows)

    def test_torn_latest_manifest_uses_previous_commit(self):
        self.store.save([self.rows[0], self.rows[1], dict(self.rows[2], status="running")], [])
        for archive in self.store._archives:
            archive._files("commit")[0][1].write_bytes(b"{")
        self.corrupt_live_slots()
        self.assertEqual(CrackStateStore(self.manager).load(), self.rows)

    def test_all_progress_manifests_broken_cold_roster_still_survives(self):
        self.store.save([dict(row, status="running") for row in self.rows], [])
        for archive in self.store._archives:
            for _, path, _ in archive._files("commit"):
                path.write_bytes(b"\x00")
        self.corrupt_live_slots()
        self.assertEqual(CrackStateStore(self.manager).load(), self.rows)

    def test_deleted_signals_never_resurrect_from_old_commit(self):
        kept = self.rows[:1]
        self.store.save(kept, [])
        for archive in self.store._archives:
            archive._files("commit")[0][1].write_bytes(b"{")
        self.corrupt_live_slots()
        self.assertEqual(CrackStateStore(self.manager).load(), kept)

    def test_clear_roster_remains_empty_when_latest_manifest_is_torn(self):
        self.store.save([], [])
        for archive in self.store._archives:
            archive._files("commit")[0][1].write_bytes(b"{")
        self.corrupt_live_slots()
        self.assertEqual(CrackStateStore(self.manager).load(), [])

    def test_rapid_progress_has_bounded_files_and_preserves_unchanged_password(self):
        rows = [dict(self.rows[0], status="cracked", final_password="synthetic"),
                self.rows[1], self.rows[2]]
        for index in range(20):
            self.store.save([rows[0], rows[1], dict(rows[2], note=str(index))], [])
        for archive in self.store._archives:
            self.assertLessEqual(len(archive._files("commit")), archive.KEEP_COMMITS * 2)
            self.assertEqual(len(archive._files("catalog")), 1)
            self.assertLessEqual(len(list((archive.root / "objects").iterdir())),
                                 archive.KEEP_COMMITS * 2 + 2)
        self.corrupt_live_slots()
        self.assertEqual(CrackStateStore(self.manager).load()[0]["final_password"], "synthetic")

    def test_real_process_exit_during_manifest_write_preserves_roster(self):
        import subprocess
        import sys
        code = """
import os
from pathlib import Path
from types import SimpleNamespace
from modules.crack_services.state_store import CrackStateStore
from modules.crack_services.state_archive import StateArchive
primary, mirror = Path(__import__('sys').argv[1]), Path(__import__('sys').argv[2])
store = CrackStateStore(SimpleNamespace(crack_state_paths=lambda: (primary, mirror),
                                       load=lambda: {'crack': {}}))
rows = store.load()
rows[-1]['note'] = 'last uncommitted progress'
original = StateArchive._write
def interrupted(self, path, raw):
    if path.name.startswith('commit-'):
        with path.open('xb') as stream:
            stream.write(raw[:17])
            stream.flush()
            os.fsync(stream.fileno())
        os._exit(73)
    original(self, path, raw)
StateArchive._write = interrupted
store.save(rows, [])
"""
        result = subprocess.run([sys.executable, "-c", code, str(self.primary), str(self.mirror)],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 73, result.stderr)
        self.corrupt_live_slots()
        self.assertEqual(CrackStateStore(self.manager).load(), self.rows)

    def test_bad_record_in_one_archive_does_not_override_healthy_mirror(self):
        rows = [self.rows[0], self.rows[1], dict(self.rows[2], note="new")]
        self.store.save(rows, [])
        archive = self.store._archives[0]
        manifest = json.loads(archive._files("commit")[0][1].read_text(encoding="utf-8"))
        (archive.root / "objects" / manifest["records"]["third"]).write_bytes(b"broken")
        self.corrupt_live_slots()
        self.assertEqual(CrackStateStore(self.manager).load(), rows)

    def test_later_saves_remain_bounded_after_corrupt_old_object(self):
        self.store.save([self.rows[0], self.rows[1], dict(self.rows[2], note="damage")], [])
        for archive in self.store._archives:
            manifest = json.loads(archive._files("commit")[0][1].read_text(encoding="utf-8"))
            (archive.root / "objects" / manifest["records"]["third"]).write_bytes(b"broken")
        restarted = CrackStateStore(self.manager)
        rows = restarted.load()
        for index in range(12):
            restarted.save([rows[0], rows[1], dict(rows[2], note=str(index))], [])
        for archive in restarted._archives:
            self.assertLessEqual(len(archive._files("commit")), archive.KEEP_COMMITS * 2)

    def test_partial_archive_write_does_not_destroy_older_generation(self):
        for archive in self.store._archives:
            original = archive._write
            def fail_manifest(path, raw, original=original):
                if path.name.startswith("commit-"):
                    path.write_bytes(raw[:10])
                    raise OSError("simulated crash while publishing")
                original(path, raw)
            self.addCleanup(patch.stopall)
            patch.object(archive, "_write", side_effect=fail_manifest).start()
        warning = self.store.save([self.rows[0], self.rows[1], dict(self.rows[2], note="new")], [])
        self.assertTrue(warning)
        self.corrupt_live_slots()
        self.assertEqual(CrackStateStore(self.manager).load(), self.rows)


if __name__ == "__main__":
    unittest.main()
