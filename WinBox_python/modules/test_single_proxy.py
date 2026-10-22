"""单套代理的旧配置迁移、选路和双份保存回归。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.config_services.proxy_config_manager import ProxyConfigManager, normalize_proxy_data
from modules import network_policy as policy


class SingleProxyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_legacy_primary_and_secondary_fallback(self):
        old = {'primary': {'http_host': '127.0.0.1', 'http_port': '8580'},
               'secondary': {'socks_host': '127.0.0.1', 'socks_port': '9150'}}
        self.assertEqual(normalize_proxy_data(old)['http_port'], '8580')
        self.assertEqual(normalize_proxy_data(old)['socks_port'], '')
        old['primary'] = {}
        self.assertEqual(normalize_proxy_data(old)['socks_port'], '9150')

    def test_save_keeps_legacy_backup_and_flat_schema(self):
        path = self.root / 'proxy.json'
        original = json.dumps({'secondary': {'socks_host': '::1', 'socks_port': '9150'}}).encode()
        path.write_bytes(original)
        manager = ProxyConfigManager(path)
        self.assertEqual(manager.get_socks_url(), 'socks5h://[::1]:9150')
        self.assertTrue(manager.has_any_proxy())
        self.assertEqual(path.read_bytes(), original)
        manager.save()
        self.assertEqual(path.with_name(path.name + '.before-single-proxy.bak').read_bytes(), original)
        self.assertNotIn('primary', json.loads(path.read_text()))
        self.assertNotIn('secondary', json.loads(path.read_text()))
        self.assertEqual(ProxyConfigManager(path).get_socks_url(), 'socks5h://[::1]:9150')

    def test_route_order_both_protocols_and_no_direct_fallback(self):
        manager = ProxyConfigManager(self.root / 'proxy.json')
        manager.set_proxy({'http_host':'127.0.0.1','http_port':'8580','socks_host':'127.0.0.1','socks_port':'9150'})
        with patch.object(policy, '_load_proxy_manager', return_value=manager), patch.object(policy, 'system_proxy_url', return_value='socks5h://127.0.0.1:9050'):
            routes = policy.allowed_channels(None, 'proxy')
            self.assertEqual([x.name for x in routes], ['http_proxy', 'socks_proxy', 'system_proxy'])
            self.assertEqual([x.proxy_url for x in routes], ['http://127.0.0.1:8580','socks5h://127.0.0.1:9150','socks5h://127.0.0.1:9050'])
            self.assertNotIn('direct', [x.name for x in routes])
            self.assertEqual([x.name for x in policy.allowed_channels(None, 'direct')], ['direct'])
        with patch.object(policy, '_load_proxy_manager', return_value=manager), patch.object(policy, 'system_proxy_url', return_value=manager.get_socks_url()):
            self.assertEqual(len(policy.allowed_channels(None, 'proxy')), 2)

    def test_invalid_complete_proxy_cannot_be_saved(self):
        manager = ProxyConfigManager(self.root / 'proxy.json')
        for data in ({'socks_host':'127.0.0.1','socks_port':'bad'}, {'socks_host':'127.0.0.1','socks_port':'0'},
                     {'http_host':'http://localhost','http_port':'8580'}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                manager.set_proxy(data)
        self.assertFalse(manager.path.exists())

    def test_incomplete_proxy_can_be_saved_and_is_skipped(self):
        cases = [
            ({'http_host':'127.0.0.1','socks_host':'127.0.0.1','socks_port':'1082'}, ['socks_proxy']),
            ({'http_port':'8580','socks_host':'127.0.0.1','socks_port':'1082'}, ['socks_proxy']),
            ({'http_host':'127.0.0.1','http_port':'8580','socks_host':'127.0.0.1'}, ['http_proxy']),
            ({'http_host':'127.0.0.1','http_port':'8580','socks_port':'1082'}, ['http_proxy']),
            ({'http_host':'127.0.0.1','socks_host':'127.0.0.1'}, []),
        ]
        for data, expected in cases:
            with self.subTest(data=data):
                manager = ProxyConfigManager(self.root/'partial.json')
                manager.set_proxy(data)
                manager.save()
                reloaded = ProxyConfigManager(manager.path)
                self.assertEqual(reloaded.to_dict(), normalize_proxy_data(data))
                with patch.object(policy,'_load_proxy_manager',return_value=reloaded), patch.object(policy,'system_proxy_url',return_value=''):
                    self.assertEqual([route.name for route in policy.allowed_channels(None,'proxy')], expected)
                self.assertEqual(reloaded.has_any_proxy(), bool(expected))

    def test_both_copies_saved(self):
        with patch.dict('os.environ', {'WINBOX_USER_CONFIG_DIR':str(self.root/'user')}), patch('modules.config_services.proxy_config_manager.PROXY_CONFIG_FILE', self.root/'mirror/proxy.json'):
            manager = ProxyConfigManager()
            manager.set_proxy({'socks_host':'127.0.0.1','socks_port':'9150'})
            manager.save()
            self.assertEqual(ProxyConfigManager().to_dict(), manager.to_dict())
            self.assertTrue((self.root/'user/proxy_config.json').is_file())
            self.assertTrue((self.root/'mirror/proxy.json').is_file())

    def test_download_falls_back_from_http_to_socks(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from modules.main_pages.download.download_operations import DownloadOperationsCoordinator
        manager = ProxyConfigManager(self.root / 'proxy.json')
        manager.set_proxy({'http_host':'127.0.0.1','http_port':'8580','socks_host':'127.0.0.1','socks_port':'9150'})
        page = MagicMock()
        page.config_manager = None
        page._check_results = {'sid': {'download_url':'https://fixture.invalid/file.bin','filename':'file.bin'}}
        page._download_tasks = {}
        page.download_service.download.return_value = SimpleNamespace(gid='new-gid')
        coordinator = DownloadOperationsCoordinator.__new__(DownloadOperationsCoordinator)
        coordinator._page = page
        coordinator._software_download_dir = lambda _: self.root
        row = {'id':'sid','node':{'download_mode':'proxy'}}
        task = SimpleNamespace(software_id='sid',software_name='fixture',url='https://fixture.invalid/file.bin',filename='file.bin',
                               options={'winbox-network-channel':'http_proxy'})
        with patch.object(policy, '_load_proxy_manager', return_value=manager), patch.object(policy, 'system_proxy_url', return_value=''):
            self.assertTrue(coordinator._try_next_network_channel(task,row))
            options = page.download_service.download.call_args.kwargs['options']
            self.assertEqual(options['https-proxy'],'socks5h://127.0.0.1:9150')
            self.assertEqual(options['winbox-network-channel'],'socks_proxy')
            task.options = options
            self.assertFalse(coordinator._try_next_network_channel(task,row))

    def test_diagnostics_redact_credentials_and_accept_invalid_port(self):
        from modules.version_services.script_environment import detect_system_proxy, format_diagnostic_error
        with patch('modules.version_services.script_environment.system_proxy_url', return_value='socks5h://user:private@localhost:9150'):
            label = detect_system_proxy()
            self.assertEqual(label, 'socks5h://localhost:9150')
        message = format_diagnostic_error('failed',{'system_proxy':'none','routes':[('SOCKS','socks5h://user:private@localhost:bad','failed')]})
        self.assertNotIn('private',message)
        self.assertNotIn('user:',message)


if __name__ == '__main__':
    unittest.main()
