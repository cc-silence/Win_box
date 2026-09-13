"""TOC、目录及 ZIP 的缓存排除回归，源文件全部为临时夹具。"""

import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import build_release
from scripts.release_resources import filter_resource_toc, is_hashcat_runtime_cache


class ReleaseResourceTests(unittest.TestCase):
    def test_real_hashcat_backend_arguments_are_accepted(self):
        build_release.verify_hashcat_arguments(build_release.ROOT_DIR / "bin" / "hashcat")

    def test_unknown_argument_prevents_release(self):
        failed = SimpleNamespace(returncode=4294967295, stdout="", stderr="unknown option -- backend-ignore-metal")
        with patch.object(build_release.subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(build_release.BuildError, "argument validation failed"):
                build_release.verify_hashcat_arguments(Path("fixture"))

    def test_exact_policy_and_toc_preserve_runtime_resources(self):
        forbidden = ["bin/hashcat/hashcat.dictstat2", "resources\\BIN\\HASHCAT\\kernels\\cache.kernel",
                     "WinBox/bin/hashcat/kernels/"]
        retained = ["bin/hashcat/OpenCL/kernel.cl", "bin/hashcat/hashcat.hcstat2",
                    "bin/hashcat/modules/module_22000.dll", "bin/hashcat/kernels-other/cache",
                    "bin/other/hashcat.dictstat2", "bin/hashcat/hashcat.dictstat2.new"]
        entries = [(path, "source", "DATA") for path in forbidden + retained]
        self.assertEqual([e[0] for e in filter_resource_toc(entries)], retained)
        self.assertTrue(all(is_hashcat_runtime_cache(p) for p in forbidden))

    def test_package_cleanup_and_hash_verification_leave_source_caches(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, package = root / "source", root / "package"
            for base in (source, package):
                for name in ("hashcat.exe", "hashcat.hcstat2", "hashcat.dictstat2", "kernels/cache.kernel",
                             "OpenCL/kernel.cl", "modules/module_22000.dll"):
                    path = base / "bin/hashcat" / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(name.encode())
            with patch.object(build_release, "ROOT_DIR", source), patch.object(build_release, "PACKAGE_DIR", package), \
                    patch.object(build_release, "RESOURCES_DIR", package / "resources"), \
                    patch.object(build_release.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="v7.1.2", stderr="")):
                build_release.remove_packaged_hashcat_cache()
                build_release.verify_packaged_hashcat(strict=True)
            self.assertTrue((source / "bin/hashcat/hashcat.dictstat2").exists())
            self.assertTrue((source / "bin/hashcat/kernels/cache.kernel").exists())
            self.assertFalse((package / "bin/hashcat/kernels").exists())

    def test_zip_rejects_forbidden_cache_before_config_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("WinBox/bin/hashcat/kernels/cache.kernel", b"cache")
            with self.assertRaisesRegex(build_release.BuildError, "Forbidden Hashcat"):
                build_release.verify_zip(path)


if __name__ == "__main__":
    unittest.main()
