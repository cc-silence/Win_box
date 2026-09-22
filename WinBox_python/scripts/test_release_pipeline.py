"""发布策略的临时目录回归；不启动原生服务或访问真实用户配置。"""

import json
import marshal
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import build_release as build
from scripts import release_pipeline as pipeline


class ReleasePipelineTests(unittest.TestCase):
    def test_running_release_is_rejected_before_deletion(self):
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "WinBox"
            package.mkdir()
            sentinel = package / "keep.txt"
            sentinel.touch()
            process = SimpleNamespace(pid=123, info={"exe": str(package / "WinBox.exe")})
            with patch.object(build, "PACKAGE_DIR", package), \
                    patch("psutil.process_iter", return_value=[process]):
                with self.assertRaisesRegex(build.BuildError, "in use"):
                    build.clean_old_outputs()
            self.assertTrue(sentinel.exists())

    def test_frozen_namespace_and_stale_module(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "modules/namespace").mkdir(parents=True)
            (root / "scripts").mkdir()
            for name in ("main.py", "scripts/script_host_main.py", "modules/a.py"):
                (root / name).write_text("value = 1\n", encoding="utf-8")
            frozen = compile("value = 1\n", "fixture", "exec")
            pyz = SimpleNamespace(toc={"modules.namespace": (), "modules.a": ()},
                                  extract=lambda name: None if name.endswith("namespace") else frozen)
            archive = SimpleNamespace(toc={"fixture.pyz": ()}, extract=lambda name: marshal.dumps(frozen),
                                      open_embedded_archive=lambda name: pyz)
            with patch.object(build, "ROOT_DIR", root), \
                    patch("PyInstaller.archive.readers.CArchiveReader", return_value=archive):
                self.assertEqual(pipeline.verify_frozen_sources(build), 2)
                (root / "modules/a.py").write_text("value = 2\n", encoding="utf-8")
                with self.assertRaisesRegex(build.BuildError, "differs"):
                    pipeline.verify_frozen_sources(build)

    def test_sanitize_is_repeatable_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.json"
            package = root / "package"
            capture = package / "config" / "capture"
            capture.mkdir(parents=True)
            source.write_text(json.dumps({
                "wordlist_tools": {"inputs": ["secret"], "target": "secret", "targets": ["secret"],
                                   "operation": "split", "resume_dir": "secret"},
                "dictionary_dir": "{USER_HOME}\\bad\\{APP_DIR}\\bin"},), encoding="utf-8")
            before = source.read_bytes()
            target = capture / "crack_settings.json"
            target.write_bytes(before)
            (capture / "openwrt_settings.json").write_text(json.dumps(
                {"password": "secret", "private_key": "secret"}), encoding="utf-8")
            with patch.object(build, "PACKAGE_DIR", package):
                build.clean_package_runtime_state()
                once = target.read_bytes()
                build.clean_package_runtime_state()
                self.assertEqual(target.read_bytes(), once)
                build.verify_capture_history(package / "config")
            self.assertEqual(source.read_bytes(), before)
            data = json.loads(once)
            self.assertEqual(data["dictionary_dir"], "")
            self.assertEqual(data["wordlist_tools"]["inputs"], [])
            for field in ("operation", "resume_dir", "targets"):
                self.assertNotIn(field, data["wordlist_tools"])
            from modules.config_services.capture_settings_manager import CaptureSettingsManager
            defaults = CaptureSettingsManager.normalize_wordlist_tools(data["wordlist_tools"])
            self.assertEqual(defaults["operation"], "auto")
            self.assertEqual(defaults["resume_dir"], "")
            self.assertEqual(defaults["targets"], [])
            self.assertNotIn("secret", once.decode())

    def test_cache_invalidates_environment_policy_and_deleted_module(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "scripts").mkdir()
            for name in ("WinBox.spec", "requirements-build.txt", "scripts/release_resources.py",
                         "scripts/build_release.py", "scripts/release_pipeline.py"):
                (root / name).write_text("", encoding="utf-8")
            inputs = {"modules/a.py": (1, 2, 3)}
            with patch.object(build, "ROOT_DIR", root), \
                    patch.object(pipeline.importlib.metadata, "distributions", return_value=[]), \
                    patch.object(pipeline.platform, "python_version", return_value="3.10.11"):
                pipeline.prepare_cache(build, inputs, False)
                analysis = root / "build/WinBox"
                analysis.mkdir()
                sentinel = analysis / "Analysis-00.toc"
                sentinel.touch()
                pipeline.prepare_cache(build, inputs, False)
                self.assertTrue(sentinel.exists())
                pipeline.prepare_cache(build, {}, False)
                self.assertFalse(analysis.exists())
                analysis.mkdir()
                (root / "WinBox.spec").write_text("changed", encoding="utf-8")
                pipeline.prepare_cache(build, {}, False)
                self.assertFalse(analysis.exists())
                analysis.mkdir()
                with patch.object(pipeline.importlib.metadata, "distributions", return_value=[
                        SimpleNamespace(metadata={"Name": "fixture"}, version="2")]):
                    pipeline.prepare_cache(build, {}, False)
                self.assertFalse(analysis.exists())

    def test_host_compiles_all_scripts_in_one_process(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / "user_scripts"
            scripts.mkdir()
            (scripts / "ok.py").write_text("value = 1\n", encoding="utf-8")
            def execute(command, **kwargs):
                source = Path(command[1]).read_text(encoding="utf-8")
                compile(source, "host_check", "exec")
                self.assertIn("compile(script.read_bytes()", source)
                return SimpleNamespace(returncode=0, stdout='{"success": true, "self_test": true}')
            with patch.object(build, "PACKAGE_DIR", root), \
                    patch.object(build.subprocess, "run", side_effect=execute) as process:
                build.verify_script_host()
                self.assertEqual(process.call_count, 1)

    def test_zip_crc_inventory_and_collision(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "WinBox"
            (package / "config").mkdir(parents=True)
            required = package / "WinBox.exe"
            required.write_bytes(b"fixture")
            with patch.object(build, "DIST_DIR", root), patch.object(build, "PACKAGE_DIR", package), \
                    patch.object(build, "REQUIRED_PATHS", [required]):
                build.clean_package_runtime_state()
                (package / "config" / "capture").mkdir(parents=True, exist_ok=True)
                (package / "config/capture/crack_settings.json").write_text('{}', encoding="utf-8")
                archive = build.make_zip()
                build.verify_zip(archive)
                with self.assertRaises(FileExistsError):
                    build.make_zip()
                required.write_bytes(b"changed length")
                with self.assertRaisesRegex(build.BuildError, "inventory"):
                    build.verify_zip(archive)
                with zipfile.ZipFile(archive) as handle:
                    info = handle.getinfo("WinBox/WinBox.exe")
                    offset = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
                raw = bytearray(archive.read_bytes())
                raw[offset] ^= 0xFF
                archive.write_bytes(raw)
                with self.assertRaises((build.BuildError, zipfile.BadZipFile)):
                    build.verify_zip(archive)



if __name__ == "__main__":
    unittest.main()
