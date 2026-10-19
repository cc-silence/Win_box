"""下载安装包清理回归：所有扫描删除均在临时目录。"""
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock
from modules.config_manager import DownloadConfigManager,WINBOX_DOWNLOAD_DIR_NAME
from modules.cleanup_services.catalog import SPECS
from modules.cleanup_services.engine import CleanupEngine
from modules.cleanup_services.downloaded_packages import DownloadedPackagePolicy,KEY


class PackageCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='winbox-packages-test-')
        self.base=Path(self.tmp.name)
        self.manager=DownloadConfigManager(self.base/'config/download.ini')
        self.root=self.base/'downloads'/WINBOX_DOWNLOAD_DIR_NAME;self.root.mkdir(parents=True)
        config=self.manager.load();config.set('download','download_dir',str(self.root.parent));self.manager.save(config)
        self.state=self.base/'config/download_state.json'
        self.settings=SimpleNamespace(package_extensions=lambda:['.exe','.msi','.zip','.msu','.txt'])
        self.busy=[False]
        self.policy=DownloadedPackagePolicy(self.manager,self.settings,self.state,lambda:self.busy[0])
        self.engine=CleanupEngine({KEY:()}, {},protected=(self.root.parent,),file_policies={KEY:self.policy})
        self.spec=next(s for s in SPECS if s.key==KEY)
        self.patch=patch('modules.cleanup_services.engine.SPECS',(self.spec,));self.patch.start()
        self.cancel=Event()

    def tearDown(self):
        self.patch.stop();self.engine.close();self.tmp.cleanup()

    def write(self,name,content=b'fixture'):
        target=self.root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content);return target

    def scan(self):return self.engine.scan(self.cancel,lambda _:None)[KEY]
    def clean(self):return self.engine.clean([KEY],self.cancel,lambda _:None)

    def test_automatic_path_and_package_only_cleanup_preserve_other_content(self):
        delete=[self.write(p) for p in ('app.exe','A/setup.msi','B/archive.zip','C/update.msu')]
        keep=[self.write(p) for p in ('notes.txt','A/readme.json','A/expanded/app.exe','B/package.exe.aria2','C/metadata.winbox-download.json')]
        outside=self.base/'downloads/keep.exe';outside.write_bytes(b'personal')
        original=self.manager.path.read_bytes()
        stats=self.scan();self.assertEqual(stats['count'],4)
        self.assertEqual(self.policy.root,self.root)
        self.assertIn(str(self.root),stats['detail'])
        self.assertEqual(self.clean()['count'],4)
        self.assertFalse(any(p.exists() for p in delete))
        self.assertTrue(all(p.exists() for p in keep));self.assertTrue(outside.exists())
        self.assertTrue((self.root/'A').is_dir())
        self.assertEqual(self.manager.path.read_bytes(),original)

    def test_base_or_final_download_setting_resolves_without_duplicate_suffix(self):
        self.assertEqual(self.policy.current_root(),self.root)
        config=self.manager.load();config.set('download','download_dir',str(self.root));self.manager.save(config)
        self.assertEqual(self.policy.current_root(),self.root)

    def test_same_name_sidecar_and_pending_multi_file_batches_are_preserved(self):
        partial=self.write('A/package.exe');control=self.write('A/package.exe.aria2')
        primary=self.write('B/setup.exe');companion=self.write('B/language.zip')
        plan=self.write('B/setup.exe.winbox-download-plan.json',b'{}')
        completed=self.write('A/old.exe')
        self.assertEqual(self.scan()['count'],1)
        self.assertEqual(self.clean()['count'],1)
        self.assertFalse(completed.exists())
        self.assertTrue(all(p.exists() for p in (partial,control,primary,companion,plan)))

    def test_active_and_paused_persisted_directories_are_preserved(self):
        active=self.write('A/setup.exe');paused=self.write('B/setup.exe');old=self.write('C/setup.exe')
        self.state.write_text(json.dumps({'active':{'a':{'save_dir':str(active.parent)}},'paused':{'b':{'save_dir':str(paused.parent)}}}),encoding='utf-8')
        self.assertEqual(self.scan()['count'],1)
        self.assertEqual(self.clean()['count'],1)
        self.assertTrue(active.exists());self.assertTrue(paused.exists());self.assertFalse(old.exists())

    def test_new_sidecar_new_plan_and_changed_file_after_scan_are_skipped(self):
        partial=self.write('A/setup.exe');multi=self.write('B/setup.exe');changed=self.write('C/setup.exe')
        self.assertEqual(self.scan()['count'],3)
        self.write('A/setup.exe.aria2');self.write('B/setup.exe.winbox-download-plan.json',b'{}')
        changed.write_bytes(b'changed payload')
        result=self.clean();self.assertEqual((result['count'],result['skipped']),(0,3))
        self.assertTrue(all(p.exists() for p in (partial,multi,changed)))

    def test_download_path_change_and_new_active_transfer_refuse_cleanup(self):
        package=self.write('A/setup.exe');self.scan()
        config=self.manager.load();config.set('download','download_dir',str(self.base/'different'));self.manager.save(config)
        with self.assertRaises(ValueError):self.clean()
        self.assertTrue(package.exists())
        config.set('download','download_dir',str(self.root));self.manager.save(config)
        self.busy[0]=True
        with self.assertRaises(ValueError):self.clean()
        self.assertTrue(package.exists())

    def test_busy_or_corrupt_state_is_not_treated_as_empty_safe_directory(self):
        package=self.write('A/setup.exe');self.busy[0]=True
        self.assertGreater(self.scan()['errors'],0)
        self.busy[0]=False;self.state.write_bytes(b'bad json')
        self.assertGreater(self.scan()['errors'],0)
        self.assertTrue(package.exists())

    def test_unselected_policy_defers_configuration_and_filesystem_reads(self):
        self.policy.enabled=False
        with patch.object(self.policy,'current_root') as root:
            stats=self.scan();root.assert_not_called()
            self.assertTrue(stats['pending']);self.assertEqual(stats['count'],0)
        self.assertFalse(self.spec.recommended)


    def test_read_only_configuration_load_never_migrates_to_disk(self):
        with patch.object(self.manager,'_normalize_portable_paths',return_value=True),patch.object(self.manager,'save') as save:
            self.manager.load(migrate=False)
            save.assert_not_called()
            self.manager.load()
            save.assert_called_once()

    def test_ui_category_default_and_confirmation_show_actual_download_root(self):
        from PySide6.QtWidgets import QApplication,QDialog
        from PySide6.QtCore import Qt
        from modules import resources_rc
        from modules.main_pages.system_cleanup_page import SystemCleanupPage
        self.app=QApplication.instance() or QApplication([])
        self.write('A/setup.exe');self.scan()
        page=SystemCleanupPage()
        try:
            self.assertEqual(page.table.items[KEY].checkState(0),Qt.Unchecked)
            page.select_all(False);page.table.items[KEY].setCheckState(0,Qt.Checked)
            page.stats={KEY:dict(count=1,size=7)};page.scanned=True
            page.controller.engine=MagicMock(complete=True,file_policies={KEY:self.policy})
            dialog=MagicMock();dialog.exec.return_value=QDialog.Rejected
            with patch('modules.main_pages.system_cleanup_page.ConfirmDialog',return_value=dialog) as prompt,patch.object(page.controller,'clean') as clean:
                page._confirm_clean()
                self.assertIn(str(self.root),prompt.call_args.args[1])
                clean.assert_not_called()
        finally:page.controller.dispose();page.close();page.deleteLater();self.app.processEvents()


if __name__=='__main__':unittest.main()
