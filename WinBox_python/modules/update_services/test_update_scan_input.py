"""快照准备定向回归：方案判断对照共享规则，真实配置只在主线程读取。"""
from contextlib import ExitStack
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile
from threading import get_ident, main_thread
import unittest
from unittest.mock import patch

from modules.config_manager import DownloadConfigManager, WINBOX_DOWNLOAD_DIR_NAME
from modules.config_services.software_items_manager import SoftwareItemsConfigManager
from modules.update_services.update_scan_input import capture_update_scan_input
from modules.update_services.update_settings_manager import UpdateSettingsManager


class UpdateScanInputTests(unittest.TestCase):
    """显式临时配置和真实管理器；不加载页面、不扫描或执行更新。"""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='scan-input-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.download = DownloadConfigManager(self.root / 'download.ini')
        config = self.download.load(migrate=False)
        config.set('download', 'download_dir', str(self.root / WINBOX_DOWNLOAD_DIR_NAME))
        self.download.save(config)
        self.download.load()  # 样本初始化时完成一次性迁移，验证阶段禁止回写。
        self.software = SoftwareItemsConfigManager(self.root / 'software.json')
        self.software.save({'items': []})
        self.settings = UpdateSettingsManager(self.root / 'update.json')
        self.settings.save({'package_scan': {'custom_extensions': ['.bundle']},
                            'display_positions': {'default_id': 'vm'}})

    def capture(self):
        """只调用本次受测入口，返回独立扫描快照。"""
        return capture_update_scan_input(self.download, self.software, self.settings)

    def test_plan_flag_matches_full_normalization_for_legacy_and_malformed_values(self):
        strategies = ['download_only', 'extract_copy', 'extract_copy_dir', 'extract_copy_multi_dirs',
                      'installer', 'copy_file', 'external_script', 'custom_strategy',
                      '', None, False, 0, [], {}]
        updates = [None, [], ['download_only'], 'download_only', False, 0, {},
                   *[{'strategy': strategy} for strategy in strategies]]
        expected = [self.software.normalize_update_config(update)['strategy'] != 'download_only'
                    for update in updates]
        nodes = [dict(type='software', id=str(index), update=update) for index, update in enumerate(updates)]
        nodes.append(dict(type='software', id='missing-update'))
        with patch.object(self.software, 'load', return_value={'items': nodes}), patch.object(
                self.software, 'normalize_update_config', side_effect=AssertionError('unneeded full normalization')):
            result = self.capture()
        self.assertEqual([item.has_update_plan for item in result.items], [*expected, False])
        self.assertEqual([item.node for item in result.items], nodes)

    def test_nested_enabled_nodes_keep_deep_independence_and_raw_update_fields(self):
        node = dict(type='software', id='nested', update={
            'strategy': 'extract_copy_dir', 'target_dir': 'legacy-target',
            'display_position_ids': ['host', 'vm'], 'extra': {'values': [1, 2]},
        })
        data = {'items': [None, 'invalid', dict(type='folder', children=[
            node, dict(type='software', id='disabled', enabled=False), dict(type='other'),
        ])]}
        original = deepcopy(data)
        with patch.object(self.software, 'load', return_value=data):
            first = self.capture()
            second = self.capture()
        self.assertEqual([item.node['id'] for item in first.items], ['nested'])
        self.assertTrue(first.items[0].has_update_plan)
        self.assertEqual(data, original)
        self.assertEqual(first.items[0].node, node)
        first.items[0].node['update']['extra']['values'].append(3)
        node['update']['display_position_ids'].clear()
        self.assertEqual(second.items[0].node['update']['extra']['values'], [1, 2])
        self.assertEqual(second.items[0].node['update']['display_position_ids'], ['host', 'vm'])
        self.assertEqual(first.items[0].node['update']['display_position_ids'], ['host', 'vm'])
        self.assertEqual(node['update']['extra']['values'], [1, 2])
        self.assertEqual(first.items[0].node['update']['strategy'], 'extract_copy_dir')

    def test_real_loads_remain_once_per_capture_on_main_thread_without_config_writes(self):
        nodes = [dict(type='software', id=str(index), update={'strategy': 'extract_copy'})
                 for index in range(25)]
        self.software.save({'items': nodes})
        managers = self.download, self.software, self.settings
        def fingerprints():
            return [(hashlib.sha256(manager.path.read_bytes()).hexdigest(), manager.path.stat().st_mtime_ns)
                    for manager in managers]
        before = fingerprints()
        calls = []
        def tracked_load(manager):
            original = manager.load
            def load():
                self.assertEqual(get_ident(), main_thread().ident)
                calls.append(manager)
                return original()
            return load
        with ExitStack() as stack:
            for manager in managers:
                stack.enter_context(patch.object(manager, 'load', side_effect=tracked_load(manager)))
                stack.enter_context(patch.object(manager, 'save', side_effect=AssertionError('unexpected config write')))
            first, second = self.capture(), self.capture()
        self.assertEqual(calls, [*managers, *managers])
        self.assertEqual(before, fingerprints())
        self.assertEqual(first, second)
        self.assertEqual(len(first.items), 25)
        self.assertTrue(all(item.has_update_plan for item in first.items))
        self.assertEqual(first.download_root, self.root / WINBOX_DOWNLOAD_DIR_NAME)
        self.assertIn('.bundle', first.extensions)
        self.assertEqual(first.default_position, 'vm')
        self.assertIsNot(first.items[0].node, second.items[0].node)


if __name__ == '__main__':
    unittest.main()
