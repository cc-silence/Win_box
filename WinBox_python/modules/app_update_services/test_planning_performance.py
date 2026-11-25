"""Offline checks for bounded fingerprint reuse and an explicitly estimated preview."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from modules.app_update_services import planner
from modules.app_update_services.test_incremental import entry
from modules.app_update_services.transaction import atomic_json,apply
from modules.app_update_services.catalog import BASELINE

class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.file=self.root/'WinBox.exe';self.file.write_bytes(b'old bytes')
        self.catalog={'version':'2.1.1','files':[entry('WinBox.exe',b'new bytes')],'retired':[],'migrations':[]}
        atomic_json(self.root/BASELINE,{'version':'2.1.0','files':[entry('WinBox.exe',b'old bytes')]})

    def test_preview_never_opens_program_files(self):
        with patch.object(planner,'sha256_file',side_effect=AssertionError('preview must not hash files')):
            preview=planner.preview_plan(self.root,self.catalog)
        self.assertTrue(preview['estimated']);self.assertEqual(preview['download_bytes'],self.catalog['files'][0]['blob_size'])

    def test_download_reuses_hashes_but_changed_file_is_rechecked(self):
        cache=planner.FingerprintCache()
        with patch.object(planner,'sha256_file',wraps=planner.sha256_file) as hashed:
            a=planner.make_plan(self.root,self.catalog,cache=cache)
            b=planner.make_plan(self.root,self.catalog,cache=cache)
            self.assertEqual(a,b);self.assertEqual(hashed.call_count,1)
            self.file.write_bytes(b'user modification')
            c=planner.make_plan(self.root,self.catalog,cache=cache)
            self.assertEqual(hashed.call_count,2);self.assertEqual(c['conflicts'],[])
            self.assertEqual([item['path'] for item in c['files']],['WinBox.exe'])

    def test_requires_restart_only_for_occupied_files(self):
        self.assertFalse(planner.requires_restart({'files':[{'path':'user_scripts/a.bat'},{'path':'images/a.png'}],
                                                   'removed':[{'path':'themes/a.qss'}]}))
        self.assertTrue(planner.requires_restart({'files':[{'path':'WinBox.exe'}]}))
        self.assertTrue(planner.requires_restart({'removed':[{'path':'resources/a.dll'}]}))

    def test_prepare_guard_runs_before_any_write(self):
        stage=self.root/'.winbox-update'/('b'*64);stage.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError,'restart required'):
            apply(self.root,stage,self.catalog,prepare=lambda plan:(_ for _ in ()).throw(ValueError('restart required')))
        self.assertEqual(self.file.read_bytes(),b'old bytes')
        self.assertFalse((self.root/BASELINE).read_text(encoding='utf-8').find('new bytes')>=0)

    def test_cancel_also_applies_to_cached_files(self):
        cache=planner.FingerprintCache();planner.make_plan(self.root,self.catalog,cache=cache)
        with self.assertRaises(InterruptedError):planner.make_plan(self.root,self.catalog,lambda:True,cache)

    def test_file_mutated_during_hash_is_never_cached(self):
        cache=planner.FingerprintCache();original=planner.sha256_file
        def hash_then_change(path,cancel):
            result=original(path,cancel);path.write_bytes(b'modified during read');return result
        with patch.object(planner,'sha256_file',side_effect=hash_then_change):
            with self.assertRaisesRegex(ValueError,'changed while'):planner.make_plan(self.root,self.catalog,cache=cache)
        self.assertFalse(cache.entries)

    def test_install_does_not_trust_cached_download_plan(self):
        cache=planner.FingerprintCache();planner.make_plan(self.root,self.catalog,cache=cache)
        self.file.write_bytes(b'edited after download')
        stage=self.root/'.winbox-update'/('a'*64);stage.mkdir(parents=True)
        with patch.object(planner.FingerprintCache,'digest',side_effect=AssertionError('transaction must bypass cache')):
            with self.assertRaisesRegex(ValueError,'Staged file is missing'):apply(self.root,stage,self.catalog)
        self.assertEqual(self.file.read_bytes(),b'edited after download')

if __name__=='__main__':unittest.main()
