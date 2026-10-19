"""Archive format and merge regressions; no installed software is modified."""
import builtins
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from .archive_extractor import extract_archive, extract_nested_tar, copy_extracted_contents


class ArchivePerformanceTests(unittest.TestCase):
    def test_import_does_not_load_unused_backends(self):
        code = ("import sys; from modules.update_services import archive_extractor; "
                "assert 'py7zr' not in sys.modules; assert 'tarfile' not in sys.modules")
        result = subprocess.run([sys.executable, '-c', code], capture_output=True,
                                timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))

    def test_zip_merge_preserves_extra_files_and_all_target_copies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'package.zip'
            with zipfile.ZipFile(source, 'w') as archive:
                archive.writestr('bundle/folder/data.bin', b'new payload')
            extracted = root / 'extracted'
            self.assertTrue(extract_archive(source, extracted))
            for index in range(2):
                target = root / str(index)
                (target / 'folder').mkdir(parents=True)
                (target / 'folder/keep.cfg').write_bytes(b'user configuration')
                copy_extracted_contents(extracted, target, 'flatten_top_folder')
                self.assertEqual((target / 'folder/data.bin').read_bytes(), b'new payload')
                self.assertEqual((target / 'folder/keep.cfg').read_bytes(), b'user configuration')
            self.assertTrue((extracted / 'bundle/folder/data.bin').is_file())

    def test_tar_gzip_and_nested_tar(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for extension, mode in (('.tar', 'w'), ('.tar.gz', 'w:gz'), ('.tgz', 'w:gz')):
                package = root / ('package' + extension)
                with tarfile.open(package, mode) as archive:
                    info = tarfile.TarInfo('data.bin')
                    info.size = 7
                    archive.addfile(info, io.BytesIO(b'payload'))
                target = root / ('output' + extension)
                self.assertTrue(extract_archive(package, target))
                self.assertEqual((target / 'data.bin').read_bytes(), b'payload')
            nested = root / 'nested'
            nested.mkdir()
            (nested / 'package.tar').write_bytes((root / 'package.tar').read_bytes())
            extract_nested_tar(nested)
            self.assertEqual((nested / 'data.bin').read_bytes(), b'payload')
            self.assertFalse((nested / 'package.tar').exists())

    def test_7z_backend_and_missing_library_fallback(self):
        import py7zr
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = root / 'data.bin'
            payload.write_bytes(b'7z payload' * 1024)
            package = root / 'package.7z'
            with py7zr.SevenZipFile(package, 'w') as archive:
                archive.write(payload, 'data.bin')
            self.assertTrue(extract_archive(package, root / 'python'))
            original_import = builtins.__import__
            def missing(name, *args, **kwargs):
                if name == 'py7zr':
                    raise ImportError('optional backend absent')
                return original_import(name, *args, **kwargs)
            with patch('builtins.__import__', side_effect=missing):
                self.assertTrue(extract_archive(package, root / 'native'))
            for name in ('python', 'native'):
                self.assertEqual((root / name / 'data.bin').read_bytes(), payload.read_bytes())

    def test_corrupt_zip_does_not_look_successful(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / 'broken.zip'
            package.write_bytes(b'invalid archive')
            with self.assertRaises(zipfile.BadZipFile):
                extract_archive(package, Path(directory) / 'target')


if __name__ == '__main__':
    unittest.main()
