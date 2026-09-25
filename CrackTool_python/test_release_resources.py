"""Pure release policy tests; no real user state or runtime files are modified."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import tempfile

from scripts.release_resources import (
    filter_resource_toc, is_excluded_release_resource, verify_release_resources,
    verify_qt_dependencies,
)


class ReleaseResourceTests(unittest.TestCase):
    def test_excludes_exact_qt_paths_with_package_prefix(self):
        for path in (
            "PySide6/Qt6Quick.dll",
            "WiKey/resources/PySide6/Qt6Qml.dll",
            "resources/PySide6/Qt6QmlModels.dll",
            "resources/PySide6/Qt6VirtualKeyboard.dll",
            "PySide6/plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll",
        ):
            with self.subTest(path=path):
                self.assertTrue(is_excluded_release_resource(path))
                self.assertTrue(is_excluded_release_resource(path.upper().replace("/", chr(92))))

    def test_only_linux_hashcat_entry_removed(self):
        self.assertTrue(is_excluded_release_resource("WiKey/bin/hashcat/hashcat.bin"))
        for path in ("bin/hashcat/hashcat.exe", "bin/hashcat/modules/module_22000.dll",
                     "bin/hashcat/OpenCL/inc_common.cl", "bin/hashcat/docs/license.txt",
                     "bin/hashcat/hashcat.hcstat2", "other/hashcat.bin"):
            self.assertFalse(is_excluded_release_resource(path), path)

    def test_rendering_svg_network_and_windows_input_preserved(self):
        for path in ("PySide6/opengl32sw.dll", "PySide6/Qt6OpenGL.dll",
                     "PySide6/Qt6Gui.dll", "PySide6/Qt6Network.dll", "libcrypto-1_1.dll",
                     "PySide6/plugins/platforms/qwindows.dll",
                     "PySide6/plugins/iconengines/qsvgicon.dll",
                     "PySide6/plugins/platforminputcontexts/other.dll",
                     "other/Qt6Quick.dll"):
            self.assertFalse(is_excluded_release_resource(path), path)

    def test_cache_exclusion_retained(self):
        for path in ("bin/hashcat/hashcat.dictstat2", "WiKey/bin/hashcat/kernels/cached.bin"):
            self.assertTrue(is_excluded_release_resource(path))

    def test_toc_filter_does_not_mutate_entries(self):
        keep = ("PySide6/Qt6Gui.dll", "source.dll", "BINARY")
        omit = ("PySide6/Qt6Quick.dll", "quick.dll", "BINARY")
        entries = [keep, omit]
        self.assertEqual(filter_resource_toc(entries), [keep])
        self.assertEqual(entries, [keep, omit])

    def test_inventory_rejects_excluded_files(self):
        verify_release_resources(["WiKey/bin/hashcat/hashcat.exe"])
        with self.assertRaises(RuntimeError):
            verify_release_resources(["WiKey/bin/hashcat/hashcat.bin"])

    def test_qt_guard_rejects_normal_and_delayed_imports(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            qt = root / "resources/PySide6"
            for relative in ("opengl32sw.dll", "Qt6OpenGL.dll", "Qt6Core.dll", "Qt6Gui.dll",
                             "Qt6Widgets.dll", "Qt6Network.dll", "Qt6Svg.dll",
                             "plugins/platforms/qwindows.dll", "plugins/iconengines/qsvgicon.dll"):
                path = qt / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            for attribute in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
                binary = SimpleNamespace(parse_data_directories=lambda **kwargs: None)
                setattr(binary, attribute, [SimpleNamespace(dll=b"Qt6Qml.dll")])
                manager = MagicMock()
                manager.__enter__.return_value = binary
                with patch("pefile.PE", return_value=manager):
                    with self.assertRaisesRegex(RuntimeError, "needs excluded"):
                        verify_qt_dependencies(root)


if __name__ == "__main__":
    unittest.main()
