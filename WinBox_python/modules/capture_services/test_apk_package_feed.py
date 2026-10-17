"""apk 离线源解析与下载回归；网络全部使用替身。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from .openwrt import apk_package_feed as feed

INDEX = json.dumps({"version": 2, "architecture": "aarch64_cortex-a53",
                    "packages": {"tmux": "3.6a-r1", "lua": "5.1.5-r11"}}).encode()
SUMS = ("a" * 64 + " *packages/tmux-3.6a-r1.apk\n"
        + "b" * 64 + " *base/lua-5.1.5-r11.apk\n").encode()


class ProfileTests(unittest.TestCase):
    def test_accepts_apk_profile(self):
        profile = feed.normalize_apk_profile("25.12.0", "aarch64_cortex-a53", "apk")
        self.assertEqual((profile.release, profile.package_arch), ("25.12.0", "aarch64_cortex-a53"))

    def test_rejects_non_apk_snapshot_and_unsafe(self):
        for version, arch, manager in (("25.12.0", "aarch64_cortex-a53", "opkg"),
                                       ("SNAPSHOT", "aarch64_cortex-a53", "apk"),
                                       ("25.12.0", "", "apk"),
                                       ("25..12", "aarch64_cortex-a53", "apk")):
            with self.assertRaises(ValueError):
                feed.normalize_apk_profile(version, arch, manager)


class SourceTests(unittest.TestCase):
    def test_index_sources_primary_first(self):
        profile = feed.ApkProfile("25.12.0", "aarch64_cortex-a53")
        sources = feed.index_sources(profile)
        feeds = [item[0] for item in sources]
        self.assertEqual(feeds[:2], ["base", "base"])  # 两个镜像，主源在前
        self.assertTrue(sources[0][2].startswith("https://downloads.openwrt.org/"))
        self.assertTrue(sources[0][2].endswith("/releases/25.12.0/packages/aarch64_cortex-a53/base/index.json"))

    def test_bad_feed_rejected(self):
        with self.assertRaises(ValueError):
            feed.index_sources(feed.ApkProfile("25.12.0", "aarch64_cortex-a53"), ("nope",))


class IndexTests(unittest.TestCase):
    def test_fetch_index_json(self):
        self.assertEqual(feed.fetch_index_json("http://x", lambda url, **k: INDEX)["tmux"], "3.6a-r1")

    def test_fetch_index_json_rejects_bad(self):
        for raw in (b"<html>", b"", b'{"packages":{}}'):
            with self.assertRaises(RuntimeError):
                feed.fetch_index_json("http://x", lambda url, **k: raw)

    def test_merge_first_feed_wins_and_falls_back_mirror(self):
        calls = []

        def fetch(url, **kwargs):
            calls.append(url)
            if "downloads.openwrt.org" in url:
                raise RuntimeError("primary down")
            if "/base/" in url:
                return json.dumps({"packages": {"lua": "9.9"}}).encode()
            return json.dumps({"packages": {"lua": "5.1.5-r11", "tmux": "3.6a-r1"}}).encode()

        merged = feed.merge_index(fetch, feed.ApkProfile("25.12.0", "aarch64_cortex-a53"),
                                  feeds=("base", "packages"))
        self.assertEqual(merged["lua"].version, "9.9")       # base 先合并，不被 packages 覆盖
        self.assertEqual(merged["tmux"].version, "3.6a-r1")
        self.assertIn("archive.openwrt.org", calls[1])       # 主源失败后回退归档源

    def test_require_complete_reports_real_reason(self):
        def fetch(url, **kwargs):
            raise RuntimeError("连接超时")

        with self.assertRaisesRegex(RuntimeError, "未能完整读取 apk 官方源"):
            feed.merge_index(fetch, feed.ApkProfile("25.12.0", "aarch64_cortex-a53"),
                             feeds=("packages",), require_complete=True)


class FilenameTests(unittest.TestCase):
    def test_package_filename_allows_tilde(self):
        self.assertEqual(feed.package_filename("libuci-lua", "2025.12.02~66127cd7-r1"),
                         "libuci-lua-2025.12.02~66127cd7-r1.apk")
        self.assertTrue(feed.is_safe_apk_filename("luci-lib-jsonc-26.288.56989~75a306d.apk"))

    def test_bad_names_rejected(self):
        for name, version in (("a/b", "1"), ("tmux", "1;reboot"), ("", "1")):
            with self.assertRaises(ValueError):
                feed.package_filename(name, version)


class ShaAndDownloadTests(unittest.TestCase):
    def test_sha256sums_parsed_by_basename(self):
        table = feed.fetch_sha256sums(lambda url, **k: SUMS, feed.ApkProfile("25.12.0", "aarch64_cortex-a53"))
        self.assertEqual(table["tmux-3.6a-r1.apk"], "a" * 64)
        self.assertEqual(table["lua-5.1.5-r11.apk"], "b" * 64)

    def _package(self, payload):
        return feed.ApkPackage("tmux", "3.6a-r1", "http://src/packages/"), hashlib.sha256(payload).hexdigest()

    def test_download_verifies_and_caches(self):
        payload = b"fixture-apk"
        package, sha = self._package(payload)
        downloads = []

        def fetch(url, **kwargs):
            downloads.append(url)
            return payload

        with tempfile.TemporaryDirectory() as folder:
            paths = feed.download_apk_packages([package], {package.filename: sha}, folder, fetch)
            self.assertTrue(paths[0].is_file())
            again = feed.download_apk_packages([package], {package.filename: sha}, folder, fetch)
            self.assertEqual(len(downloads), 1)   # 第二次命中缓存
            self.assertEqual(again[0], paths[0])

    def test_download_rejects_missing_or_mismatched_hash(self):
        payload = b"fixture-apk"
        package, sha = self._package(payload)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(RuntimeError):
                feed.download_apk_packages([package], {}, folder, lambda url, **k: payload)
            with self.assertRaises(RuntimeError):
                feed.download_apk_packages([package], {package.filename: "c" * 64},
                                           folder, lambda url, **k: payload)
            self.assertFalse((Path(folder) / package.filename).exists())


class PlanTests(unittest.TestCase):
    def test_parses_installing(self):
        text = "(1/3) Installing libevent (2.1.12-r3)\n(2/3) Installing libncurses (6.4)\n(3/3) Installing tmux (3.6a-r1)\nOK: 12 MiB in 5 packages"
        self.assertEqual(feed.parse_simulate_plan(text),
                         [("libevent", "2.1.12-r3"), ("libncurses", "6.4"), ("tmux", "3.6a-r1")])

    def test_rejects_other_actions_and_empty(self):
        for text in ("(1/1) Purging nmap (7.95-r1)", "(1/1) Upgrading libc (1 -> 2)", ""):
            with self.assertRaises(ValueError):
                feed.parse_simulate_plan(text)


if __name__ == "__main__":
    unittest.main()
