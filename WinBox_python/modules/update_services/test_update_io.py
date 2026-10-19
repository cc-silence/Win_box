"""更新预检与复制提速回归；只使用自建临时文件，不更新软件或关闭进程。"""
import csv
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.platform_services import file_occupancy as occupancy
from modules.update_services import archive_extractor as archive
from modules.update_services import process_preflight as preflight
from modules.update_services.file_inventory import iter_files


class OccupancyTests(unittest.TestCase):
    def test_batch_modules_exact_names_and_image_paths(self):
        stream = io.StringIO()
        csv.writer(stream).writerows([
            ["app.exe", "12", "a.dll, b.dll, A.DLL"],
            ["other.exe", "14", "not-a.dll"],
        ])
        paths = ["C:/fixture/a.dll", "C:/fixture/b.dll", "C:/fixture/app.exe"]
        with patch.object(occupancy, "subprocess_creationflags", return_value=0), patch.object(occupancy, "is_windows", return_value=True), patch.object(
            occupancy.subprocess, "check_output", return_value='"app.exe","12","a.dll, b.dll"\n'
        ) as query, patch.object(occupancy, "list_processes_by_names", return_value=[
            {"name": "app.exe", "pid": "12"}, {"name": "app.exe", "pid": "99"},
        ]) as snapshot, patch.object(
            occupancy, "get_process_executable_path",
            side_effect=["C:/fixture/app.exe", "C:/elsewhere/app.exe"],
        ):
            result = occupancy.find_file_holders(paths)
        self.assertEqual(query.call_count, 2)
        snapshot.assert_called_once_with(["app.exe"])
        self.assertEqual([x["pid"] for x in result[paths[0]]], ["12"])
        self.assertEqual([x["pid"] for x in result[paths[1]]], ["12"])
        self.assertEqual(result[paths[2]], [{"name": "app.exe", "pid": "12", "own_image": True}])

    def test_empty_query_and_timeout_are_not_cached(self):
        with patch.object(occupancy.subprocess, "check_output") as query:
            self.assertEqual(occupancy.find_file_holders([]), {})
            query.assert_not_called()
        with patch.object(occupancy, "subprocess_creationflags", return_value=0), patch.object(occupancy, "is_windows", return_value=True), patch.object(
            occupancy.subprocess, "check_output",
            side_effect=subprocess.TimeoutExpired("tasklist", 5),
        ) as query:
            for _ in range(2):
                with self.assertRaises(occupancy.FileHolderLookupError):
                    occupancy.find_file_holders(["C:/fixture/a.dll"])
            self.assertEqual(query.call_count, 2)

    def test_unknown_image_remains_visible(self):
        with patch.object(occupancy, "subprocess_creationflags", return_value=0), patch.object(occupancy, "is_windows", return_value=True), patch.object(
            occupancy.subprocess, "check_output", return_value=""
        ), patch.object(occupancy, "list_processes_by_names",
                       return_value=[{"name": "app.exe", "pid": "21"}]), patch.object(
            occupancy, "get_process_executable_path", return_value=None
        ):
            result = occupancy.find_file_holders(["C:/fixture/app.exe"])
        self.assertTrue(result["C:/fixture/app.exe"][0]["own_image"])


class PreflightTests(unittest.TestCase):
    def test_overlapping_directories_probe_once_and_recheck_fresh(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            child = root / "child"
            child.mkdir()
            (child / "a.dll").touch()
            (root / "b.exe").touch()
            config = {"target_dirs": [str(root), str(child), str(root)], "target_dir": str(root)}
            with patch("builtins.open", side_effect=PermissionError("fixture")), patch.object(
                preflight, "find_file_holders", side_effect=lambda paths: {p: [] for p in paths}
            ) as query:
                for _ in range(2):
                    result = preflight.collect_locked_target_files(config)
                    self.assertEqual(len(result), 2)
                    self.assertEqual(len(set(p for p, _ in result)), 2)
                self.assertEqual(query.call_count, 2)
                self.assertEqual(len(query.call_args.args[0]), 2)

    def test_zip_precise_scan_keeps_other_target(self):
        import zipfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a, b = root / "a", root / "a/sub"
            b.mkdir(parents=True)
            (a / "app.exe").touch()
            (b / "app.exe").touch()
            (a / "unrelated.dll").touch()
            package = root / "fixture.zip"
            with zipfile.ZipFile(package, "w") as z:
                z.writestr("app.exe", b"data")
            config = {"strategy": "extract_copy", "_preflight_package_path": str(package),
                      "target_dirs": [str(a), str(b)]}
            with patch("builtins.open", side_effect=PermissionError("fixture")), patch.object(
                preflight, "find_file_holders", side_effect=lambda paths: {p: [] for p in paths}
            ):
                result = preflight.collect_locked_target_files(config)
            self.assertEqual({Path(p) for p, _ in result}, {a / "app.exe", b / "app.exe"})

    def test_no_locks_still_probes_files(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "file"
            p.write_bytes(b"unchanged")
            self.assertEqual(preflight.collect_locked_target_files({"target_dirs": [directory]}), [])
            self.assertEqual(p.read_bytes(), b"unchanged")


class CopyTests(unittest.TestCase):
    def test_retry_only_failed_file_preserves_extras_and_metadata(self):
        from collections import Counter
        import shutil
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, target = root / "source", root / "target"
            (source / "folder").mkdir(parents=True)
            (target / "folder").mkdir(parents=True)
            for name in ["good", "busy"]:
                (source / "folder" / name).write_bytes(name.encode())
            (target / "folder/keep").write_bytes(b"user")
            calls = Counter()
            def copy(src, dst):
                calls[Path(src).name] += 1
                if Path(src).name == "busy" and calls["busy"] == 1:
                    raise PermissionError("fixture")
                return shutil.copy2(src, dst)
            with patch.object(archive, "copy2", side_effect=copy), patch.object(
                archive, "copytree",
                side_effect=lambda *args, **kwargs: shutil.copytree(*args, copy_function=copy, **kwargs),
            ), patch.object(archive.time, "sleep") as sleep:
                archive.copy_extracted_contents(source, target, "keep_structure")
            self.assertEqual(calls, {"good": 1, "busy": 2})
            self.assertLessEqual(sleep.call_count, 1)
            self.assertEqual((target / "folder/keep").read_bytes(), b"user")
            self.assertEqual((target / "folder/busy").read_bytes(), b"busy")
            self.assertEqual((target / "folder/good").stat().st_mtime_ns,
                             (source / "folder/good").stat().st_mtime_ns)

    def test_persistent_failure_bounded_and_reported(self):
        import shutil
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "source/folder").mkdir(parents=True)
            (root / "source/folder/busy").touch()
            with patch.object(archive, "copy2", side_effect=PermissionError("fixture")) as copy, patch.object(
                archive.time, "sleep"
            ) as sleep, patch.object(
                archive, "copytree",
                side_effect=lambda *args, **kwargs: shutil.copytree(*args, copy_function=archive.copy2, **kwargs),
            ):
                with self.assertRaises(shutil.Error):
                    archive.copy_extracted_contents(root / "source", root / "target", "keep_structure")
            self.assertEqual(copy.call_count, 3)
            self.assertEqual(sleep.call_count, 1)

    def test_unreadable_file_blocks_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "busy").touch()
            with patch("builtins.open", side_effect=PermissionError("fixture")):
                self.assertFalse(archive.verify_extracted_files_readable(directory)[0])

    def test_inventory_order_matches_original_flatten_collisions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ["a", "b"]:
                (root / name).mkdir()
                (root / name / "duplicate").write_bytes(name.encode())
            (root / "top").touch()
            self.assertEqual(list(iter_files(root)), [p for p in root.rglob("*") if p.is_file()])

class IncompleteCheckTests(unittest.TestCase):
    def test_running_executable_needs_no_external_module_query(self):
        path = "C:/fixture/app.exe"
        with patch.object(occupancy, "is_windows", return_value=True), patch.object(
            occupancy, "list_processes_by_names", return_value=[{"name": "app.exe", "pid": "42"}]
        ), patch.object(occupancy, "get_process_executable_path", return_value=path), patch.object(
            occupancy.subprocess, "check_output"
        ) as query:
            result = occupancy.find_file_holders([path])
        query.assert_not_called()
        self.assertEqual(result[path][0]["pid"], "42")

    def test_timeout_preserves_partial_holders_and_known_processes(self):
        holders = {"C:/fixture/busy.dll": [{"name": "helper.exe", "pid": "73"}]}
        error = occupancy.FileHolderLookupError("warning", holders)
        with patch.object(preflight, "configured_running_processes",
                          return_value=[{"name": "app.exe", "pid": "42"}]), patch.object(
            preflight, "collect_locked_target_files", side_effect=error
        ), patch.object(preflight, "get_process_executable_path", return_value="C:/fixture/helper.exe"), patch(
            "logging.Logger.warning"
        ):
            plan = preflight.build_process_close_plan({})
        self.assertNotIn("error", plan)
        self.assertEqual(plan["all_pids"], [42, 73])
        self.assertEqual(plan["warnings"], ["warning"])
        self.assertEqual(plan["locked_files"], list(holders.items()))

    def test_process_query_failure_is_warning(self):
        with patch.object(preflight, "configured_running_processes", side_effect=OSError("fixture")), patch.object(
            preflight, "collect_locked_target_files", return_value=[]
        ), patch("logging.Logger.warning"):
            plan = preflight.build_process_close_plan({})
        self.assertTrue(plan["warnings"])
        self.assertNotIn("error", plan)

    def test_shared_deadline_does_not_query_every_file_after_timeout(self):
        with patch.object(occupancy, "subprocess_creationflags", return_value=0), patch.object(
            occupancy, "is_windows", return_value=True
        ), patch.object(occupancy, "list_processes_by_names", return_value=[]), patch.object(
            occupancy.time, "monotonic", side_effect=[100, 101, 106]
        ), patch.object(occupancy.subprocess, "check_output", return_value="") as query:
            with self.assertRaises(occupancy.FileHolderLookupError) as caught:
                occupancy.find_file_holders(["C:/fixture/a.dll", "C:/fixture/b.dll"])
        self.assertEqual(query.call_count, 1)
        self.assertEqual(query.call_args.kwargs["timeout"], 4)
        self.assertEqual(query.call_args.args[0][2], "a.dll")
        self.assertEqual(len(caught.exception.holders), 2)

    def test_warning_reaches_ui_and_continues_update(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from modules.main_pages import update_preflight_controller as controller
        page = SimpleNamespace(_preflight_workers={}, _preflight_threads={},
                               _append_info=Mock(), _set_rows_status=Mock())
        config = {}
        row = {"id": "fixture", "name": "fixture"}
        context = (row, Path("package.zip"), config, "extract_copy", Mock(), "")
        instance = SimpleNamespace(_page=page, _pending_process_preflights={"fixture": context},
                                   _continue_after_process_preflight=Mock())
        plan = {"running_configured": [], "locked_files": [], "all_pids": [],
                "system_names": set(), "warnings": ["fixture warning"]}
        with patch.object(controller, "confirm_process_close_plan", return_value="continue"), patch.object(
            controller, "sync_preflight_update_config"
        ):
            controller.UpdatePreflightController._on_process_plan_scanned(instance, "fixture", plan)
        instance._continue_after_process_preflight.assert_called_once()
        self.assertTrue(config["_process_preflight_completed"])
        self.assertIn("fixture warning", page._append_info.call_args.args[0])
        page._set_rows_status.assert_not_called()


if __name__ == "__main__":
    unittest.main()
