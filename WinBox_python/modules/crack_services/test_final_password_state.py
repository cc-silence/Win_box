"""最终密码与导出文件独立生命周期；只用临时合成记录。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .crack_service import CrackService
from .models import CrackTarget, TargetGroup
from .state_store import CrackStateStore
from .target_groups import group_result_directory


class FinalPasswordStateTests(unittest.TestCase):
    """真实终局写盘与重新加载，不启动计算或外部设备。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manager = CaptureSettingsManager(self.root / "settings.json")
        self.service = self.restart()
        self.service._last_options = dict(output_dir=str(self.root / "results"), auto_open_dir=False)
        targets = [CrackTarget(hash_file=str(self.root / (identity + ".22000")),
            source=str(self.root / "source" / (identity + ".cap")), ssid="Fixture", target_id=identity,
            group_id="g" if identity == "one" else "") for identity in ("one", "two")]
        self.assertTrue(self.service._commit_structure(targets, [TargetGroup("g", "Group")]))

    def restart(self):
        service = CrackService()
        self.addCleanup(service.deleteLater)
        service.configure_state(self.manager)
        self.assertFalse(service._state_error)
        return service

    def found(self, identity="one", password=" fixture-secret "):
        self.service._on_target_done(dict(target_id=identity, cracked=True, password=password))
        return next(t for t in self.service.snapshot.targets if t.target_id == identity)

    def test_export_delete_restart_reset_and_failed_rerun_keep_table_password(self):
        notices = []
        self.service.passwordFound.connect(lambda _name, _path, key: notices.append(self.service.take_found_password(key)))
        target = self.found()
        self.assertEqual(notices, [" fixture-secret "])
        result = Path(target.result_file)
        self.assertEqual(result.parent.name, "Group")
        self.assertEqual(result.read_text(encoding="utf-8"),
                         "信号名称：Fixture\n文件名称：one.cap\n密码： fixture-secret \n")
        result.unlink()
        service = self.restart()
        service.reset_targets(["one"])
        service._on_target_started("one")
        service._on_target_done(dict(target_id="one", error="fixture failure"))
        service = self.restart()
        target = next(t for t in service.snapshot.targets if t.target_id == "one")
        self.assertEqual(target.status, "failed")
        with patch.object(Path, "open", side_effect=AssertionError("display must not read exports")):
            self.assertEqual(service.password_for_display(target), " fixture-secret ")
        from modules.main_pages.packet_capture.crack.crack_target_table import CrackTargetTable
        table = CrackTargetTable()
        self.addCleanup(table.deleteLater)
        table.set_targets(service.snapshot.targets, {target.hash_file: service.password_for_display(target)},
                          groups=service.snapshot.groups)
        self.assertEqual(table._items["one"].text(4), " fixture-secret ")
        record = next(t for t in service._state_store.load() if t["target_id"] == "one")
        self.assertEqual(record["final_password"], " fixture-secret ")
        self.assertNotIn("fixture-secret", repr(service.snapshot))
        self.assertNotIn("fixture-secret", repr(service.saved_targets_snapshot()))
        self.manager.save({"crack": {"targets": service.saved_targets_snapshot()}})
        self.assertNotIn("fixture-secret", self.manager.path.read_text(encoding="utf-8"))

    def test_row_and_group_deletion_only_remove_owned_passwords(self):
        one, two = self.found(), self.found("two", "other-secret")
        previous = self.service._state_store.path.read_bytes()
        with patch.object(self.service._state_store, "save", side_effect=OSError("fixture denied")):
            self.assertFalse(self.service.delete_group("g"))
        self.assertEqual(self.service._state_store.path.read_bytes(), previous)
        self.assertEqual(self.service.password_for_display(one), " fixture-secret ")
        self.assertTrue(self.service._persist_targets(recover=True))
        self.assertTrue(self.service.delete_group("g"))
        self.assertEqual(self.service.password_for_display(one), "")
        self.assertNotIn("one", self.service._final_passwords)
        service = self.restart()
        self.assertEqual(service.password_for_display(service.snapshot.targets[0]), "other-secret")
        self.assertEqual(service.remove_targets(["two"]), 1)
        self.assertEqual(service._state_store.load(), [])
        self.assertEqual(service._final_passwords, {})
        self.assertTrue(Path(one.result_file).exists())
        self.assertTrue(Path(two.result_file).exists())

    def test_legacy_formats_migrate_once_and_missing_result_stays_unknown(self):
        for text, expected in (("SSID\tsource\tpassword\nFixture\tC:/one.cap\t left\tright \n", " left\tright "),
                               ("信号名称：Fixture\n文件名称：one.cap\n密码： value \n", " value ")):
            result = self.root / "legacy.txt"
            result.write_text(text, encoding="utf-8")
            records = [dict(t, result_file=str(result)) for t in self.service.saved_targets_snapshot()]
            CrackStateStore(self.manager).save(records, [dict(group_id="g", name="Group")])
            migrated = self.restart()
            result.unlink()
            loaded = self.restart()
            self.assertTrue(all(loaded.password_for_display(t) == expected for t in loaded.snapshot.targets))
            self.assertTrue(all(t["final_password"] == expected for t in migrated._state_store.load()))
        CrackStateStore(self.manager).save(records, [dict(group_id="g", name="Group")])
        loaded = self.restart()
        self.assertTrue(all(loaded.password_for_display(t) == "" for t in loaded.snapshot.targets))

    def test_group_rename_safe_collisions_and_unique_exports(self):
        first = Path(self.found().result_file)
        second = Path(self.found().result_file)
        self.assertNotEqual(first, second)
        self.assertTrue(self.service.rename_group("g", "Renamed"))
        third = Path(self.found().result_file)
        self.assertEqual(third.parent.name, "Renamed")
        self.assertTrue(first.exists())
        self.assertEqual(Path(self.found("two").result_file).parent, third.parent.parent)
        groups = [TargetGroup(str(i), name) for i, name in enumerate(("../outside", "CON", "a/b", "a:b", "con.txt"))]
        paths = [group_result_directory(self.root, g.group_id, groups) for g in groups]
        self.assertEqual(len({str(p).casefold() for p in paths}), len(paths))
        self.assertTrue(all(p.resolve().parent == self.root.resolve() for p in paths))

    def test_control_characters_export_losslessly_without_hidden_tabs(self):
        password = "a\tb\nc"
        target = self.found(password=password)
        text = Path(target.result_file).read_text(encoding="utf-8")
        self.assertNotIn("\t", text)
        self.assertEqual(len(text.splitlines()), 3)
        self.assertTrue(text.endswith("$HEX[" + password.encode().hex() + "]\n"))
        from .state_store import legacy_final_password
        self.assertEqual(legacy_final_password(target.result_file), password)
        literal = self.found(password="$HEX[6162]")
        self.assertEqual(legacy_final_password(literal.result_file), "$HEX[6162]")
        service = self.restart()
        self.assertEqual(service.password_for_display(next(t for t in service.snapshot.targets if t.target_id == "one")), "$HEX[6162]")


if __name__ == "__main__":
    unittest.main()
