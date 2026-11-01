"""Retired resource guards; all archives and directories are temporary."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from scripts import build_release, release_pipeline
from scripts.release_resources import filter_resource_toc, is_removed_crack_resource


class ReleaseResourceTests(unittest.TestCase):
    def test_toc_excludes_entire_engine_scripts_and_cracking_configs(self):
        forbidden = ["config/capture/openwrt_settings.json", "config/capture_settings.json",
                     "bin/router_terminal/winbox_terminal.dll", "bin/openwrt_signal/catalog.json","bin/hashcat", "bin/hashcat/hashcat.exe", "resources/BIN/HASHCAT/OpenCL/kernel.cl",
                     "WinBox/bin/hashcat/modules/module_22000.dll", "config/capture/crack_ui.json",
                     "config/capture_settings.crack-state.json",
                     "user_scripts/download_link/python/\u4e0b\u8f7d_hashcat.py",
                     "user_scripts/download_link/python/__pycache__/\u4e0b\u8f7d_hashcat.cpython-310.pyc",
                     "user_scripts/update/hashcat_\u66f4\u65b0.bat"]
        retained = ["bin/crack_password.txt", "bin/other/hashcat.exe", "bin/hashcat-other/tool",

                    "user_scripts/update/other.bat", "captures/target.22000", "captures/target.hccapx"]
        self.assertTrue(all(is_removed_crack_resource(p) for p in forbidden))
        self.assertTrue(all(not is_removed_crack_resource(p) for p in retained))
        self.assertEqual([e[0] for e in filter_resource_toc([(p, "source", "DATA") for p in forbidden+retained])],retained)

    def test_zip_rejects_engine_not_only_cache(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/f"WinBox_v{build_release.read_app_version()}_20261017_2300.zip"
            for name in ("WinBox/bin/hashcat/hashcat.exe", "WinBox/user_scripts/update/hashcat_\u66f4\u65b0.bat"):
                with zipfile.ZipFile(path,"w") as archive:archive.writestr(name,b"fixture")
                with self.assertRaisesRegex(build_release.BuildError,"Forbidden retired cracking"):
                    build_release.verify_zip(path)

    def test_directory_rejects_retired_resource_before_required_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);(root/"bin/hashcat").mkdir(parents=True)
            with patch.object(build_release,"PACKAGE_DIR",root):
                with self.assertRaisesRegex(build_release.BuildError,"Forbidden retired cracking"):
                    build_release.verify_required_paths()

    def test_source_inventory_uses_same_retired_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);(root/"bin/hashcat").mkdir(parents=True)
            (root/"bin/hashcat/hashcat.exe").write_bytes(b"retired")
            (root/"bin/crack_password.txt").write_bytes(b"retained")
            with patch.object(build_release,"ROOT_DIR",root):
                inventory=release_pipeline.source_inventory(build_release)
            self.assertEqual(set(inventory),{"bin/crack_password.txt"})


if __name__ == "__main__":unittest.main()
