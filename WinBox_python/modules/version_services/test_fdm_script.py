"""FDM \u68c0\u6d4b\u7684\u65e0\u7a97\u53e3\u6267\u884c\u4e0e\u7ed3\u679c\u89e3\u6790\u79bb\u7ebf\u9a8c\u8bc1\u3002"""
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

class FdmScriptTests(unittest.TestCase):
    def setUp(self):
        path=Path(__file__).resolve().parents[2]/'user_scripts/download_link/python/\u4e0b\u8f7d_FDM.py'
        spec=importlib.util.spec_from_file_location('fdm_fixture',path)
        self.script=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.script)

    def test_curl_timeout_and_html_preserved(self):
        html='FDM 6.35.1 <a href="/fdm_x64_setup.exe">download</a>'
        with patch.dict(self.script.os.environ,{'WINBOX_CURL':'fixture-curl.exe'}), patch.object(
            self.script.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=(html+'\n__WINBOX_HTTP_STATUS__=200').encode())
        ) as run:
            self.assertEqual(self.script.fetch_html('https://fixture.invalid'),html)
        self.assertEqual(run.call_args.kwargs['timeout'],30)
        self.assertEqual(self.script.find_download(html,'x64')['version'],'6.35.1')

    def test_http_failure_is_reported(self):
        with patch.dict(self.script.os.environ,{'WINBOX_CURL':'fixture-curl.exe'}), patch.object(
            self.script.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=b'blocked\n__WINBOX_HTTP_STATUS__=403')
        ), patch.object(self.script,'fail',side_effect=RuntimeError('reported')) as fail:
            with self.assertRaises(RuntimeError):self.script.fetch_html('https://fixture.invalid')
        self.assertIn('403',fail.call_args.args[0])


class BundledCurlScriptTests(unittest.TestCase):
    """\u9a8c\u8bc1\u5176\u4ed6\u5185\u7f6e curl \u68c0\u6d4b\u5165\u53e3\u540c\u6837\u5728\u540e\u53f0\u8fd0\u884c\u3002"""

    def test_vpngate_and_freegate_keep_timeout_and_results(self):
        root=Path(__file__).resolve().parents[2]/'user_scripts/download_link/python'
        fixtures=(
            ('*_VPNGate.py','fetch_download_page','<a href="https://fixture.invalid/vpngate-client.zip">download</a>'),
            ('*_\u81ea\u7531\u95e8.py','fetch_filenames','<a href="/freegate-release/freegate-release.github.io/blob/gh-pages/files/fg.exe">freegate-release</a>'),
        )
        for pattern,method,html in fixtures:
            path=next(root.glob(pattern))
            with self.subTest(script=path.name):
                spec=importlib.util.spec_from_file_location('curl_fixture',path)
                script=importlib.util.module_from_spec(spec);spec.loader.exec_module(script)
                # Freegate constructs its expected repository path from constants.
                if hasattr(script,'GITHUB_OWNER'):
                    html=f'<a href="/{script.GITHUB_OWNER}/{script.GITHUB_REPO}/blob/gh-pages/files/fg.exe">freegate-release</a>'
                with patch.dict(script.os.environ,{'WINBOX_CURL':str(path)}),patch.object(
                    script.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=html.encode())
                ) as run:
                    result=getattr(script,method)()
                self.assertGreater(run.call_args.kwargs['timeout'],0)
                self.assertEqual(result,['fg.exe'] if hasattr(script,'GITHUB_OWNER') else html)
