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


    def test_exact_policy_and_toc_preserve_runtime_resources(self):
        forbidden = ["bin/hashcat/hashcat.dictstat2", "resources\\BIN\\HASHCAT\\kernels\\cache.kernel",
                     "WinBox/bin/hashcat/kernels/"]
        retained = ["bin/hashcat/OpenCL/kernel.cl", "bin/hashcat/hashcat.hcstat2",
                    "bin/hashcat/modules/module_22000.dll", "bin/hashcat/kernels-other/cache",
                    "bin/other/hashcat.dictstat2", "bin/hashcat/hashcat.dictstat2.new"]
        entries = [(path, "source", "DATA") for path in forbidden + retained]
        self.assertEqual([e[0] for e in filter_resource_toc(entries)], ["bin/other/hashcat.dictstat2"])
        self.assertTrue(all(is_hashcat_runtime_cache(p) for p in forbidden))


    def test_zip_rejects_forbidden_cache_before_config_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("WinBox/bin/hashcat/kernels/cache.kernel", b"cache")
            with self.assertRaisesRegex(build_release.BuildError, "Forbidden Hashcat"):
                build_release.verify_zip(path)


if __name__ == "__main__":
    unittest.main()
