"""聊天软件清理回归；所有删除仅使用测试临时数据。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from contextlib import contextmanager
from pathlib import Path
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import MagicMock,patch
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication,QDialog
from modules import resources_rc
from modules.cleanup_services.catalog import SPECS,load_rules
from modules.cleanup_services.engine import CleanupEngine
from modules.config_manager import BASE_DIR
from modules.main_pages.system_cleanup_page import SystemCleanupPage

CHAT_KEYS=('signal_cache','signal_updates','signal_media','signal_stickers','simplex_cache','simplex_media')


class ChatCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='winbox-chat-test-')
        self.root=Path(self.temp.name)
        self.rules=load_rules(BASE_DIR/'bin/cleanup')
        self.cancel=Event()

    def tearDown(self):
        self.app.processEvents();self.temp.cleanup()

    def write(self,path,content=b'fixture'):
        target=self.root/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
        return target

    @contextmanager
    def engine(self,keys,process_check=None):
        specs=tuple(s for s in SPECS if s.key in keys)
        engine=CleanupEngine({s.key:self.rules[s.key] for s in specs},{'AppData':str(self.root)},process_check=process_check)
        try:
            with patch('modules.cleanup_services.engine.SPECS',specs):yield engine
        finally:engine.close()

    def test_signal_cache_preserves_all_chat_data_and_update_packages(self):
        delete=[self.write('Signal/'+name+'/nested/cache.bin') for name in ('Cache','Code Cache','GPUCache','DawnGraphiteCache','DawnWebGPUCache','GrShaderCache','ShaderCache')]
        keep=[self.write('Signal/'+name) for name in ('sql/db.sqlite','sql/db.sqlite-wal','config.json','Local Storage/account','attachments.noindex/aa/encrypted','stickers.noindex/pack','avatars.noindex/avatar','drafts.noindex/draft','downloads.noindex/part','update-cache/package.exe','optionalResources/model','logs/current.log')]
        with self.engine(['signal_cache']) as engine:
            value=engine.scan(self.cancel,lambda _:None)
            self.assertEqual(value['signal_cache']['count'],7)
            self.assertEqual(engine.clean(['signal_cache'],self.cancel,lambda _:None)['count'],7)
        self.assertFalse(any(p.exists() for p in delete))
        self.assertTrue(all(p.read_bytes()==b'fixture' for p in keep))

    def test_signal_media_and_stickers_are_separate_and_databases_untouched(self):
        media=self.write('Signal/attachments.noindex/ab/without-extension')
        sticker=self.write('Signal/stickers.noindex/pack/sticker')
        keep=[self.write('Signal/'+name) for name in ('sql/db.sqlite','sql/db.sqlite-shm','config.json','avatars.noindex/avatar','drafts.noindex/draft','downloads.noindex/unfinished')]
        with self.engine(['signal_media','signal_stickers']) as engine:
            engine.scan(self.cancel,lambda _:None)
            engine.clean(['signal_media'],self.cancel,lambda _:None)
        self.assertFalse(media.exists());self.assertTrue(sticker.exists())
        self.assertTrue(all(p.exists() for p in keep))
        with self.engine(['signal_stickers']) as engine:
            engine.scan(self.cancel,lambda _:None);engine.clean(['signal_stickers'],self.cancel,lambda _:None)
        self.assertFalse(sticker.exists());self.assertTrue(all(p.exists() for p in keep))

    def test_update_packages_and_simplex_temporary_cache_keep_recent_files(self):
        now=time.time_ns()+8*86400*10**9
        for key,folder in [('signal_updates','Signal/update-cache'),('simplex_cache','SimpleX/tmp')]:
            old=self.write(folder+'/old')
            recent=self.write(folder+'/recent')
            os.utime(recent,ns=(now,now))
            with self.engine([key]) as engine,patch('modules.cleanup_services.engine.time.time_ns',return_value=now):
                value=engine.scan(self.cancel,lambda _:None)
                self.assertEqual(value[key]['count'],1)
                self.assertEqual(value[key]['excluded'],1)
                engine.clean([key],self.cancel,lambda _:None)
            self.assertFalse(old.exists());self.assertTrue(recent.exists())

    def test_simplex_standard_files_only_not_database_backups_or_exports(self):
        media=self.write('SimpleX/simplex_v1_files/image.encrypted')
        keep=[self.write(name) for name in ('SimpleX/simplex_v1_chat.db','SimpleX/simplex_v1_agent.db','SimpleX/simplex_v1_chat.db.bak','SimpleX/preferences.properties','SimpleX/simplex_v1_assets/wallpapers/wallpaper','SimpleX/remote_hosts/other-host/file','SimpleX/backup.zip','Temp/simplex/export.zip')]
        with self.engine(['simplex_media']) as engine:
            value=engine.scan(self.cancel,lambda _:None)
            self.assertEqual(value['simplex_media']['count'],1)
            engine.clean(['simplex_media'],self.cancel,lambda _:None)
        self.assertFalse(media.exists());self.assertTrue(all(p.exists() for p in keep))

    def test_absent_software_returns_empty_without_creating_data_directories(self):
        with self.engine(CHAT_KEYS) as engine:
            stats=engine.scan(self.cancel,lambda _:None)
            self.assertTrue(all(item['count']==0 and item['errors']==0 for item in stats.values()))
        self.assertFalse((self.root/'Signal').exists());self.assertFalse((self.root/'SimpleX').exists())

    def test_running_chat_software_is_never_cleaned_before_close_confirmation(self):
        from modules.platform_services.cleanup_processes import FORCE_NAMES
        paths=[self.write('Signal/attachments.noindex/file'),self.write('SimpleX/simplex_v1_files/file')]
        running=[True]
        with self.engine(['signal_media','simplex_media'],lambda names:running[0]) as engine:
            stats=engine.scan(self.cancel,lambda _:None)
            self.assertTrue(all(item['blocked'] for item in stats.values()))
            running[0]=False;engine.scan(self.cancel,lambda _:None)
            running[0]=True
            result=engine.clean(['signal_media','simplex_media'],self.cancel,lambda _:None)
            self.assertEqual((result['count'],result['skipped']),(0,2))
        self.assertTrue(all(p.exists() for p in paths))
        for spec in SPECS:
            if spec.key in CHAT_KEYS:
                self.assertTrue(spec.processes)
                self.assertTrue({name.lower() for name in spec.processes}&FORCE_NAMES)
        self.assertFalse({"node.exe","npm.exe","update.exe","signalsetup.exe"}&FORCE_NAMES)

    def test_chat_group_defaults_and_cancel_warning_never_start_cleanup(self):
        page=SystemCleanupPage()
        try:
            chat=page.table.items['signal_media'].parent()
            self.assertEqual(chat.text(0),'聊天软件')
            self.assertEqual(chat.childCount(),6)
            for key in ('signal_media','signal_stickers','simplex_media'):
                self.assertEqual(page.table.items[key].checkState(0),Qt.Unchecked)
            page.select_all(False)
            page.table.items['signal_media'].setCheckState(0,Qt.Checked)
            page.stats={'signal_media':dict(count=1,size=80)};page.scanned=True
            confirm=MagicMock();confirm.exec.return_value=QDialog.Rejected
            with patch('modules.main_pages.system_cleanup_page.ConfirmDialog',return_value=confirm) as dialog,patch.object(page.controller,'clean') as clean:
                page._confirm_clean()
                title,text=dialog.call_args.args[:2]
                self.assertIn('不可恢复',text)
                self.assertIn('无法打开',text)
                self.assertIn('文字聊天',text)
                self.assertIn('永久删除',dialog.call_args.kwargs['yes_text'])
                self.assertIn('Signal',text)
                self.assertNotIn('SimpleX',text)
                clean.assert_not_called()
            confirm.exec.return_value=QDialog.Accepted
            with patch('modules.main_pages.system_cleanup_page.ConfirmDialog',return_value=confirm),patch.object(page.controller,'clean',return_value=True) as clean:
                page._confirm_clean()
                clean.assert_called_once_with(['signal_media'])
        finally:page.controller.dispose();page.close();page.deleteLater()

    def test_normal_cache_confirmation_has_no_media_delete_wording(self):
        page=SystemCleanupPage()
        try:
            page.select_all(False);page.table.items['signal_cache'].setCheckState(0,Qt.Checked)
            page.stats={'signal_cache':dict(count=1,size=80)};page.scanned=True
            confirm=MagicMock();confirm.exec.return_value=QDialog.Rejected
            with patch('modules.main_pages.system_cleanup_page.ConfirmDialog',return_value=confirm) as dialog:
                page._confirm_clean()
                self.assertNotIn('无法打开',dialog.call_args.args[1])
                self.assertEqual(dialog.call_args.kwargs['yes_text'],'开始清理')
        finally:page.controller.dispose();page.close();page.deleteLater()


    def wait_idle(self,controller):
        deadline=time.monotonic()+4
        while controller.active and time.monotonic()<deadline:
            self.app.processEvents();time.sleep(0.01)
        self.app.processEvents()
        self.assertFalse(controller.active)

    def test_force_signal_skip_and_cancel_only_close_confirmed_chat_process(self):
        from modules.cleanup_services.controller import CleanupController
        from PySide6.QtWidgets import QHBoxLayout
        for choice in (0,1,2):
            with self.subTest(choice=choice):
                scans=[]
                class Engine:
                    complete=False
                    def scan(self,cancel,report):scans.append(True);return {}
                    def close(self):pass
                controller=CleanupController(engine_factory=Engine)
                page=SystemCleanupPage(controller=controller)
                dialog=QDialog(page);dialog.button_layout=QHBoxLayout(dialog)
                dialog.exec=MagicMock(return_value=choice)
                try:
                    with patch('modules.platform_services.process_service.list_processes_by_names',return_value=[dict(name='Signal.exe',pid='12'),dict(name='node.exe',pid='13')]),patch('modules.main_pages.system_cleanup_page.ConfirmDialog',return_value=dialog) as prompt,patch('modules.platform_services.cleanup_processes.stop_confirmed_software',return_value=dict(remaining=[],failures=[])) as stop:
                        page.start_scan();page.start_scan();self.wait_idle(controller)
                        self.assertEqual(prompt.call_args.kwargs['yes_text'],'强制关闭并重新扫描')
                        self.assertIn('signal.exe',prompt.call_args.args[1])
                        self.assertIn('仍会跳过',prompt.call_args.args[1])
                        self.assertIn('node.exe',prompt.call_args.args[1])
                        self.assertEqual(len(scans),0 if choice==0 else 1)
                        self.assertEqual(stop.call_count,1 if choice==1 else 0)
                        if choice==1: self.assertEqual(stop.call_args.args[0],{'signal.exe'})
                finally:controller.dispose();page.close();page.deleteLater()

    def test_only_updater_running_does_not_offer_false_force_close(self):
        from modules.cleanup_services.controller import CleanupController
        controller=CleanupController()
        try:
            with patch('modules.platform_services.process_service.list_processes_by_names',return_value=[dict(name='Update.exe',pid='12')]),patch('modules.platform_services.cleanup_processes.stop_confirmed_software') as stop:
                controller.preflight(['signal_updates']);self.wait_idle(controller)
                self.assertEqual(controller.running_keys,{'signal_updates'})
                self.assertEqual(controller.force_stop_keys,set())
                self.assertFalse(controller.force_stop(['signal_updates']))
                stop.assert_not_called()
        finally:controller.dispose()

    def test_simplex_force_close_is_scoped_to_preflight_and_selected_category(self):
        from modules.cleanup_services.controller import CleanupController
        controller=CleanupController()
        try:
            with patch('modules.platform_services.process_service.list_processes_by_names',return_value=[dict(name='SimpleX.exe',pid='12')]),patch('modules.platform_services.cleanup_processes.stop_confirmed_software',return_value=dict(remaining=[],failures=[])) as stop:
                controller.preflight(['simplex_media']);self.wait_idle(controller)
                self.assertEqual(controller.force_stop_keys,{'simplex_media'})
                self.assertFalse(controller.force_stop(['signal_media']))
                stop.assert_not_called()
                controller.preflight(['simplex_media']);self.wait_idle(controller)
                self.assertTrue(controller.force_stop(['simplex_media']));self.wait_idle(controller)
                self.assertEqual(stop.call_args.args[0],{'simplex.exe'})
        finally:controller.dispose()


if __name__=='__main__':unittest.main()
