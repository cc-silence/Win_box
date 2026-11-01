"""下载元数据解析回归，只使用本地夹具。"""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
import os

ROOT = Path(__file__).resolve().parents[1]


def provider(pattern, name):
    """按路径加载脚本的纯解析入口，不运行命令行。"""
    path = next((ROOT / "user_scripts/download_link/python").glob(pattern))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def failure(message, **_extra):
    raise ValueError(message)


TOR = provider("*Tor浏览器.py", "tor_metadata_tests")
VERA = provider("*VeraCrypt.py", "vera_metadata_tests")


class TorMetadataTests(unittest.TestCase):
    def setUp(self):
        self.patcher = patch.object(TOR, "fail", side_effect=failure)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def metadata(self, version="16.0", arch="x64"):
        platform = {"x64": "x86_64", "x86": "i686"}[arch]
        return {"version": version, "binary": f"https://dist.torproject.org/torbrowser/{version}/tor-browser-windows-{platform}-portable-{version}.exe"}

    def test_two_three_four_component_versions_and_architectures(self):
        for version in ("16.0", "15.0.26", "15.0.26.1"):
            for arch in ("x64", "x86"):
                with self.subTest(version=version, arch=arch):
                    result = TOR.parse_release_metadata(self.metadata(version, arch), arch, "fixture")
                    self.assertEqual((result["version"], result["architecture"]), (version, arch))
                    self.assertTrue(result["filename"].endswith(version + ".exe"))

    def test_invalid_version_values(self):
        for version in (None, 16.0, "", "16", "16..0", "v16.0", "16.0beta", "16.0.1.2.3", "１６.０"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                TOR.parse_release_metadata(dict(self.metadata(), version=version), "x64", "fixture")

    def test_url_identity_architecture_and_version_must_match(self):
        valid = self.metadata()["binary"]
        invalid = [valid.replace("https:", "http:"), valid.replace("dist.torproject.org", "example.com"),
                   valid.replace("dist.torproject.org", "user@dist.torproject.org"), valid + "?other=1", valid + "#fragment",
                   valid.replace("x86_64", "i686"), valid.replace("/16.0/", "/15.0/"), valid.replace("portable-16.0", "portable-15.0"),
                   valid + ";other", valid.replace("dist.torproject.org", "[invalid"), valid.replace("16.0.exe", "16.0.exe\n")]
        for url in invalid:
            with self.subTest(url=url), self.assertRaises(ValueError):
                TOR.parse_release_metadata(dict(self.metadata(), binary=url), "x64", "fixture")

    def test_missing_download_url_and_unsupported_architecture(self):
        for data, arch in (({"version": "16.0"}, "x64"), (self.metadata(), "arm64")):
            with self.subTest(arch=arch), self.assertRaises(ValueError):
                TOR.parse_release_metadata(data, arch, "fixture")


class VeraMetadataTests(unittest.TestCase):
    def link(self, version="1.26.29", host="github"):
        if host == "github":
            return f"https://github.com/veracrypt/VeraCrypt/releases/download/VeraCrypt_{version}/VeraCrypt.Setup.{version}.exe"
        return f"https://launchpad.net/veracrypt/trunk/{version}/+download/VeraCrypt%20Setup%20{version}.exe"

    def page(self, *urls):
        return "".join(f'<a href="{url}"><span>installer</span></a>' for url in urls)

    def test_windows_link_beats_higher_linux_version_and_changed_heading(self):
        page = "<h3>Latest Stable Releases</h3><p>Linux 1.26.30; Windows 1.26.29</p>"
        page += self.page(self.link(), "https://github.com/veracrypt/VeraCrypt/releases/download/VeraCrypt_1.26.30/veracrypt-1.26.30-setup.tar.bz2")
        result = VERA.parse_windows_installer(page)
        self.assertEqual(result["version"], "1.26.29")
        self.assertEqual(result["url"], self.link())
        self.assertEqual(result["filename"], "VeraCrypt_Setup_1.26.29.exe")

    def test_legacy_launchpad_and_duplicate_mirrors(self):
        self.assertEqual(VERA.parse_windows_installer(self.page(self.link(host="launchpad")))["version"], "1.26.29")
        self.assertEqual(VERA.parse_windows_installer(self.page(self.link(), self.link(), self.link(host="launchpad")))["url"], self.link())

    def test_conflicting_windows_versions_fail_without_picking_highest(self):
        with self.assertRaises(ValueError):
            VERA.parse_windows_installer(self.page(self.link(), self.link("1.26.30")))

    def test_untrusted_wrong_release_and_noninstaller_links_rejected(self):
        url = self.link()
        invalid = [url.replace("github.com", "example.com"), url.replace("https:", "http:"),
                   url.replace("github.com", "user@github.com"), url.replace("/veracrypt/VeraCrypt/", "/other/VeraCrypt/"),
                   url.replace("/VeraCrypt_1.26.29/", "/VeraCrypt_1.26.30/"), url.replace(".Setup.", ".Portable."),
                   url.replace(".exe", ".exe.sig"), url.replace(".exe", ".msi"), url + "?other=1", url + "#fragment", "https://[invalid"]
        for link in invalid:
            with self.subTest(link=link), self.assertRaises(ValueError):
                VERA.parse_windows_installer(self.page(link))

    def test_empty_error_and_title_only_pages_fail(self):
        for page in ("", "<html>maintenance</html>", "Latest Stable Release - 1.26.29"):
            with self.subTest(page=page), self.assertRaises(ValueError):
                VERA.parse_windows_installer(page)

    def test_transport_is_bounded_and_keeps_certificate_validation(self):
        marker = "\n__WINBOX_EFFECTIVE_URL__="
        response = Mock(returncode=0, stderr=b"", stdout=(self.page(self.link()) + marker + VERA.DOWNLOAD_PAGE).encode())
        environment = {"WINBOX_CURL": str(ROOT / "bin/curl/curl.exe")}
        with patch.dict(os.environ, environment), patch.object(VERA.subprocess, "run", return_value=response) as request:
            self.assertEqual(VERA.fetch_windows_release()["version"], "1.26.29")
            command = request.call_args.args[0]
            self.assertEqual(command[1], "--disable")
            self.assertNotIn("-k", command)
            self.assertNotIn("--insecure", command)
            self.assertEqual(command[command.index("--max-filesize") + 1], str(VERA.MAX_PAGE_BYTES))
            self.assertEqual(request.call_args.kwargs["timeout"], VERA.REQUEST_TIMEOUT + 5)
        response.returncode = 60
        response.stderr = b"certificate verification failed"
        with patch.dict(os.environ, environment), patch.object(VERA, "fail", side_effect=failure), patch.object(VERA.subprocess, "run", return_value=response) as request:
            with self.assertRaises(ValueError):
                VERA.fetch_windows_release()
            request.assert_called_once()

    def test_foreign_redirect_and_oversized_page_fail(self):
        environment = {"WINBOX_CURL": str(ROOT / "bin/curl/curl.exe")}
        for url, body in (("https://example.com/Downloads.html", "page"), (VERA.DOWNLOAD_PAGE, "x" * (VERA.MAX_PAGE_BYTES + 1))):
            response = Mock(returncode=0, stderr=b"", stdout=(body + "\n__WINBOX_EFFECTIVE_URL__=" + url).encode())
            with patch.dict(os.environ, environment), patch.object(VERA, "fail", side_effect=failure), patch.object(VERA.subprocess, "run", return_value=response), self.assertRaises(ValueError):
                VERA.fetch_windows_release()


if __name__ == "__main__":
    unittest.main()
