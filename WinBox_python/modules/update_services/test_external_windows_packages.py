"""\u5916\u90e8 Windows \u8865\u4e01\u8bc6\u522b\u4e0e\u5b89\u88c5\u524d\u6821\u9a8c\u56de\u5f52\uff0c\u4e0d\u6267\u884c\u5b89\u88c5\u3002"""
import ast
import hashlib
import importlib.util
import json
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from modules.update_services.update_package_scanner import UpdatePackageScanner
from modules.update_services.windows_update_package_metadata import metadata_path

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / 'user_scripts/update/windows_patch_diagnostics.py'
spec = importlib.util.spec_from_file_location('patch_validation_fixture', HELPER)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
TARGET = dict(product='Windows 10', release='1809', build='17763')


class ExternalWindowsPackageTests(unittest.TestCase):
    def make_package(self, root):
        data = b'MSCF' + b'fixture-data' * 50
        digest = hashlib.sha1(data).hexdigest()
        path = root / f'windows10.0-kb5129238-x64_{digest}.msu'
        path.write_bytes(data)
        return path

    def test_scan_accepts_missing_receipt_without_fabricating_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.make_package(Path(tmp))
            scanner = UpdatePackageScanner.__new__(UpdatePackageScanner)
            scanner.skipped_unverified_windows_packages = []
            scanner.external_windows_packages = []
            node = dict(name='Win10 1809', update=dict(update_script='x/\u5b89\u88c5Windows\u8865\u4e01.py'))
            self.assertEqual(scanner._filter_windows_update_packages(node, [path]), [path])
            self.assertFalse(metadata_path(path).exists())
            self.assertEqual(len(scanner.external_windows_packages), 1)
            metadata_path(path).write_text('{}', encoding='utf-8')
            self.assertEqual(scanner._filter_windows_update_packages(node, [path]), [])

    def test_external_integrity_architecture_build_and_cancellation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.make_package(Path(tmp))
            self.assertTrue(helper.validate_external_package(path, TARGET, '17763', 'x64')[0])
            self.assertFalse(helper.validate_external_package(path, TARGET, '19044', 'x64')[0])
            self.assertFalse(helper.validate_external_package(path, TARGET, '17763', 'x86')[0])
            self.assertFalse(helper.validate_external_package(path, TARGET, '17763', 'x64', lambda: True)[0])
            path.write_bytes(b'MSCF' + b'changed')
            self.assertFalse(helper.validate_external_package(path, TARGET, '17763', 'x64')[0])

    def test_unfinished_and_invalid_container_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.make_package(Path(tmp))
            partial = path.with_name(path.name + '.aria2')
            partial.touch()
            self.assertFalse(helper.validate_external_package(path, TARGET, '17763', 'x64')[0])
            partial.unlink()
            path.write_bytes(b'not-an-msu')
            self.assertFalse(helper.validate_external_package(path, TARGET, '17763', 'x64')[0])

    def test_installer_missing_receipt_uses_external_validation_only(self):
        source = next(p for p in (ROOT/'user_scripts/update').glob('*.py')
                      if p.name.startswith('\u5b89\u88c5Windows'))
        tree = ast.parse(source.read_text(encoding='utf-8'))
        function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name=='validate_package_release')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scope = dict(Path=Path, re=re, json=json, WINDOWS_RELEASE_TARGETS={'Win10 1809':TARGET},
                         sys=SimpleNamespace(getwindowsversion=lambda:SimpleNamespace(build=17763)),
                         detect_architecture=lambda:'x64', CANCEL_PATH=root/'cancel',
                         validate_external_package=helper.validate_external_package)
            exec(compile(ast.Module(body=[function],type_ignores=[]),str(source),'exec'),scope)
            path = self.make_package(root)
            self.assertTrue(scope['validate_package_release'](path,'Win10 1809')[0])
            metadata_path(path).write_text('{',encoding='utf-8')
            self.assertFalse(scope['validate_package_release'](path,'Win10 1809')[0])

if __name__=='__main__':
    unittest.main()
