"""内核架构命名与 Bitvise 退出码回归；只操作临时目录，不运行安装器。"""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.update_services.package_naming import resolve_rename_source
from modules.update_services import strategy_executor as strategy
from modules.update_services import process_preflight as preflight

UPDATE_DIR = Path(__file__).resolve().parents[2] / "user_scripts/update"


def load_bitvise():
    """按用户脚本的独立运行环境导入，不触发 main() 或安装命令。"""
    path = next(UPDATE_DIR.glob("*BitviseSSH.py"))
    spec = importlib.util.spec_from_file_location("bitvise_update_fixture", path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(UPDATE_DIR))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


class ArchitectureTests(unittest.TestCase):
    def test_aliases_ambiguity_and_legacy_rules(self):
        for arch, canonical in [("amd64", "amd64"), ("386", "386"), ("x64", "amd64"),
                                ("x86_64", "amd64"), ("arm64", "arm64")]:
            self.assertEqual(resolve_rename_source("app-{PACKAGE_ARCH}.exe", f"app-windows-{arch}-v1.zip"),
                             f"app-{canonical}.exe")
        for package in ("unknown.zip", "app-amd64-386.zip", ""):
            with self.assertRaises(ValueError):
                resolve_rename_source("app-{PACKAGE_ARCH}.exe", package)
        self.assertEqual(resolve_rename_source("legacy.exe"), "legacy.exe")

    def test_both_architectures_use_current_payload_not_stale_other_architecture(self):
        for family in ["mihomo", "hysteria"]:
            for arch in ["386", "amd64"]:
                with self.subTest(family=family, arch=arch), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    package = root / f"{family}-windows-{arch}.exe"
                    package.write_bytes(b"current payload")
                    targets = [root / "first", root / "second"]
                    other = "amd64" if arch == "386" else "386"
                    for target in targets:
                        target.mkdir()
                        (target / f"{family}-windows-{other}.exe").write_bytes(b"stale")
                    config = {"target_dirs": [str(t) for t in targets], "rename_enabled": True,
                              "rename_rules": [{"source": str(t / f"{family}-windows-{{PACKAGE_ARCH}}.exe"),
                                                "name": f"{family}.exe"} for t in targets],
                              "_process_preflight_completed": True}
                    seen = []
                    def firewall(cfg, dirs, sid):
                        for target in dirs:
                            self.assertEqual((target / f"{family}.exe").read_bytes(), b"current payload")
                            self.assertEqual((target / f"{family}-windows-{other}.exe").read_bytes(), b"stale")
                        seen.append(True)
                        return True, []
                    with patch.object(strategy, "apply_firewall_rules", side_effect=firewall):
                        ok, _ = strategy.StrategyExecutor.execute("multi_target_copy", config, package, None, "fixture")
                    self.assertTrue(ok)
                    self.assertEqual(seen, [True])

    def test_mihomo_zip_preflight_and_runtime_agree(self):
        import zipfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "installed"
            target.mkdir()
            (target / "mihomo.exe").write_bytes(b"old")
            (target / "mihomo-windows-386.exe").touch()
            package = root / "mihomo-windows-386-v1.2.zip"
            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr("mihomo-windows-386.exe", b"new")
            config = {"strategy": "extract_copy", "target_dirs": [str(target)],
                      "_preflight_package_path": str(package), "_process_preflight_completed": True,
                      "rename_enabled": True, "rename_rules": [
                          {"source": str(target / "mihomo-windows-{PACKAGE_ARCH}.exe"), "name": "mihomo.exe"}]}
            candidates = preflight.archive_target_files(config, [target])
            self.assertIn(target / "mihomo.exe", candidates)
            self.assertIn(target / "mihomo-windows-386.exe", candidates)
            with patch.object(strategy, "apply_firewall_rules", return_value=(True, [])):
                ok, _ = strategy.StrategyExecutor.execute("extract_copy", config, package, None, "fixture")
            self.assertTrue(ok)
            self.assertEqual((target / "mihomo.exe").read_bytes(), b"new")

    def test_unknown_architecture_fails_before_deleting(self):
        config = {"rename_enabled": True, "rename_rules": [{"source": "app-{PACKAGE_ARCH}.exe", "name": "app.exe"}]}
        with patch.object(strategy, "apply_delete_paths") as delete:
            ok, _ = strategy.StrategyExecutor.execute("multi_target_copy", config, Path("unknown.exe"), None, "fixture")
        self.assertFalse(ok)
        delete.assert_not_called()

    def test_current_configuration_keeps_architecture_template_after_normalization(self):
        from modules.config_services.software_items_manager import SoftwareItemsConfigManager
        manager = SoftwareItemsConfigManager.__new__(SoftwareItemsConfigManager)
        data = json.loads((UPDATE_DIR.parents[1] / "config/software_items.json").read_text(encoding="utf-8-sig"))
        found = []
        def walk(value):
            if isinstance(value, dict):
                if value.get("type") == "software" and value.get("id") in (
                    "babd7ce36b2c421885637079c3f08c90", "mihomo-fixture"
                ):
                    found.append(value)
                if value.get("type") == "software" and str(value.get("name", "")).startswith("mihomo"):
                    found.append(value)
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)
        walk(data)
        self.assertEqual(len(found), 2)
        for item in found:
            normalized = manager.normalize_update_config(item["update"])
            self.assertEqual(len(normalized["rename_rules"]), 2)
            for rule in normalized["rename_rules"]:
                self.assertIn("{PACKAGE_ARCH}", rule["source"])


class BitviseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = load_bitvise()

    def test_permission_grants_use_one_walk_without_changing_rights(self):
        for env, expected_user in [({"USERNAME": "fixture", "USERDOMAIN": "HOST"},
                                    "HOST\\fixture:(OI)(CI)M"), ({}, None)]:
            with self.subTest(env=env), tempfile.TemporaryDirectory() as directory:
                target = Path(directory) / "install with spaces"
                with patch.dict(self.script.os.environ, env, clear=True), patch.object(
                    self.script, "run_command", return_value=subprocess.CompletedProcess([], 0)
                ) as run:
                    self.script.prepare_install_dir(target)
                self.assertEqual(run.call_count, 2)
                self.assertEqual(run.call_args_list[0].args[0],
                                 ["icacls", str(target), "/inheritance:d"])
                grants = ["*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F",
                          "*S-1-5-32-545:(OI)(CI)RX"]
                if expected_user:
                    grants.append(expected_user)
                self.assertEqual(run.call_args_list[1].args[0],
                                 ["icacls", str(target), "/grant", *grants, "/T"])
                self.assertEqual(run.call_args_list[1].kwargs, {"timeout": 60})

    def test_permission_failure_still_stops_install_preparation(self):
        for results in [[subprocess.CompletedProcess([], 1)],
                        [subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 1)]]:
            with self.subTest(results=results), tempfile.TemporaryDirectory() as directory:
                with patch.object(self.script, "run_command", side_effect=results) as run:
                    with self.assertRaises(RuntimeError):
                        self.script.prepare_install_dir(Path(directory) / "installed")
                self.assertEqual(run.call_count, len(results))

    def test_official_warning_range_and_fatal_exit_codes(self):
        for code in [0, 1, 2, 4, 16, 21, 63, 108, 118, 153, 220]:
            with self.subTest(code=code), patch.object(self.script, "run_command",
                return_value=subprocess.CompletedProcess([], code, "", "")
            ):
                if 0 <= code <= 63:
                    note = self.script.run_installer(Path("installer.exe"), Path("target"))
                    self.assertEqual(bool(note), code != 0)
                else:
                    with self.assertRaises(RuntimeError):
                        self.script.run_installer(Path("installer.exe"), Path("target"))

    def test_warning_reaches_completion_note_and_missing_exe_still_fails(self):
        for main_exists in [False, True]:
            with self.subTest(main_exists=main_exists), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                installer = root / "setup.exe"
                installer.touch()
                target = root / "installed"
                target.mkdir()
                if main_exists:
                    (target / "BvSsh.exe").write_bytes(b"fixture")
                workspace = root / "work"
                workspace.mkdir()
                note = workspace / "winbox-update-note.txt"
                note.write_text("stale", encoding="utf-8")
                output = []
                def finish(payload, exit_code=0):
                    output.append(payload)
                    raise SystemExit(exit_code)
                argv = ["fixture.py", str(installer), str(target), ".", "fixture", str(workspace)]
                with patch.object(self.script.sys, "argv", argv), patch.object(
                    self.script, "prepare_install_dir"
                ) as prepare, patch.object(self.script, "run_installer", return_value="fixture warning"), patch.object(
                    self.script, "output_json", side_effect=finish
                ), patch.object(self.script, "log"), self.assertRaises(SystemExit) as stopped:
                    self.script.main()
                self.assertEqual(stopped.exception.code, 0 if main_exists else 1)
                self.assertEqual(output[-1]["success"], main_exists)
                self.assertEqual(note.exists(), main_exists)
                if main_exists:
                    self.assertEqual(note.read_text(encoding="utf-8"), "fixture warning")

    def test_current_installer_output_has_specific_chinese_warning(self):
        from user_scripts.update.bitvise_installer_result import installer_warning_message
        note = installer_warning_message(1,
            "Warning: Adding directory to system's %PATH% failed.\n"
            "Removing registry key failed: Windows error 5\nWinFsp is already installed.")
        self.assertIn("PATH", note)
        self.assertNotIn("fixture", note)
        self.assertGreater(len(note), 50)

    def test_command_timings_logged_on_success_and_timeout(self):
        for failure in [False, True]:
            with self.subTest(failure=failure), patch.object(self.script, "log") as log, patch.object(
                self.script.time, "monotonic", side_effect=[100.0, 101.25]
            ), patch.object(self.script.subprocess, "run",
                            **({"side_effect": subprocess.TimeoutExpired("fixture", 1)} if failure else
                               {"return_value": subprocess.CompletedProcess([], 0, "", "")})):
                if failure:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        self.script.run_command(["fixture.exe"])
                else:
                    self.assertEqual(self.script.run_command(["fixture.exe"]).returncode, 0)
            self.assertTrue(any("1.250" in str(call.args) for call in log.call_args_list))


if __name__ == "__main__":
    unittest.main()
