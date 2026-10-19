"""Legacy Qt runtime cleanup preserves ownership and active-use boundaries."""
import tempfile
import unittest
from pathlib import Path
from modules.app_update_services.transaction import atomic_json
from modules.platform_services.app_update_runtime import cleanup_runtime,runtime_lock,prune_runtimes

class LegacyRuntimeCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.stage=self.root/".winbox-update"/("b"*64)
        self.runtime=self.stage/"ui-runtime";self.runtime.mkdir(parents=True)
        atomic_json(self.runtime/"runtime.json",{"owner":"WinBoxUpdateRuntime","state":"ready"})
        (self.runtime/"Qt6Widgets.dll").write_bytes(b"legacy copy")
    def test_cleanup_waits_for_active_window(self):
        with runtime_lock(self.runtime):self.assertFalse(cleanup_runtime(self.stage))
        self.assertTrue(cleanup_runtime(self.stage));self.assertFalse(self.runtime.exists())
    def test_unknown_folder_is_preserved_and_escaping_path_rejected(self):
        (self.runtime/"runtime.json").unlink()
        self.assertFalse(cleanup_runtime(self.stage));self.assertTrue((self.runtime/"Qt6Widgets.dll").exists())
        with self.assertRaises(ValueError):cleanup_runtime(self.root)
    def test_unused_copies_reclaimed_but_recovery_snapshot_preserved(self):
        current=self.stage.parent/("c"*64);current.mkdir()
        atomic_json(self.stage/"journal.json",{"state":"applying"})
        prune_runtimes(current);self.assertTrue(self.runtime.exists())
        atomic_json(self.stage/"journal.json",{"state":"complete"})
        prune_runtimes(current);self.assertFalse(self.runtime.exists())

if __name__=="__main__":unittest.main()
