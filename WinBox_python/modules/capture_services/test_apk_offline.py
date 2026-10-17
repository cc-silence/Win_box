"""apk 离线安装编排回归；远程执行/上传/下载全部使用替身。"""
import hashlib
import json
import tempfile
import unittest
from types import SimpleNamespace as NS

from .openwrt import apk_offline

DEVICE = NS(version="25.12.0", package_architecture="aarch64_cortex-a53",
            package_manager="apk", target="mediatek/filogic")

PAYLOADS = {
    "lua-5.1.5-r11.apk": b"lua-apk",
    "libevent-2.1.12-r3.apk": b"libevent-apk",
    "tmux-3.6a-r1.apk": b"tmux-apk",
    "luci-lib-jsonc-26.288.56989~75a306d.apk": b"jsonc-apk",
}
PLAN = "(1/4) Installing lua (5.1.5-r11)\n(2/4) Installing libevent (2.1.12-r3)\n" \
       "(3/4) Installing tmux (3.6a-r1)\n(4/4) Installing luci-lib-jsonc (26.288.56989~75a306d)\n"


def fake_fetch(url, **kwargs):
    if url.endswith("/packages.adb"):
        return b"ADB-INDEX"
    if url.endswith("/sha256sums"):
        return "\n".join(f"{hashlib.sha256(raw).hexdigest()} *pkg/{name}"
                         for name, raw in PAYLOADS.items()).encode()
    if url.endswith("/index.json"):
        if "/base/" in url:
            return json.dumps({"packages": {"lua": "5.1.5-r11"}}).encode()
        if "/luci/" in url:
            return json.dumps({"packages": {"luci-lib-jsonc": "26.288.56989~75a306d"}}).encode()
        return json.dumps({"packages": {"tmux": "3.6a-r1", "libevent": "2.1.12-r3"}}).encode()
    for name, raw in PAYLOADS.items():
        if url.endswith("/" + name):
            return raw
    raise RuntimeError("unexpected url " + url)


class Recorder:
    def __init__(self):
        self.commands = []
        self.uploads = []

    def stage(self, name, command, timeout, label):
        self.commands.append((name, command))
        return PLAN if name == "apk_simulate_plan" else ""

    def uploader(self, local, remote):
        self.uploads.append((local, remote))


class OfflineApkTests(unittest.TestCase):
    def install(self, wanted=("tmux",)):
        recorder = Recorder()
        with tempfile.TemporaryDirectory() as folder:
            installer = apk_offline.ApkOfflineInstaller(
                recorder.stage, tell=lambda *_a: None, uploader=recorder.uploader, fetch=fake_fetch)
            planned = installer.install(wanted, DEVICE, folder)
        return recorder, planned

    def test_full_flow_uploads_indexes_packages_and_installs(self):
        recorder, planned = self.install()
        self.assertEqual(planned[0], ("lua", "5.1.5-r11"))
        remotes = [remote for _local, remote in recorder.uploads]
        # 四个索引都传到了各自的 feed 目录
        for feed in ("target", "base", "packages", "luci"):
            self.assertIn(f"{apk_offline.REMOTE_ROOT}/{feed}/packages.adb", remotes)
        # 计划里的包按来源目录传回
        self.assertIn(f"{apk_offline.REMOTE_ROOT}/base/lua-5.1.5-r11.apk", remotes)
        self.assertIn(f"{apk_offline.REMOTE_ROOT}/packages/tmux-3.6a-r1.apk", remotes)
        self.assertIn(f"{apk_offline.REMOTE_ROOT}/luci/luci-lib-jsonc-26.288.56989~75a306d.apk", remotes)

    def test_repos_simulate_install_and_cleanup_commands(self):
        recorder, _ = self.install()
        joined = "\n".join(command for _name, command in recorder.commands)
        self.assertIn("repos.list", joined)
        simulate = next(c for n, c in recorder.commands if n == "apk_simulate_plan")
        self.assertIn("--simulate", simulate)
        self.assertIn("--allow-untrusted", simulate)
        self.assertIn("--repositories-file", simulate)
        install = next(c for n, c in recorder.commands if n == "apk_install")
        self.assertIn("apk add --allow-untrusted --repositories-file", install)
        self.assertTrue(any(n == "apk_cleanup" and "rm -rf" in c for n, c in recorder.commands))

    def test_unknown_planned_package_is_rejected(self):
        recorder = Recorder()

        def plan_stage(name, command, timeout, label):
            recorder.commands.append((name, command))
            if name == "apk_simulate_plan":
                return "(1/1) Installing mystery (1.0-r1)\n"
            return ""

        with tempfile.TemporaryDirectory() as folder:
            installer = apk_offline.ApkOfflineInstaller(
                plan_stage, uploader=lambda *_a: None, fetch=fake_fetch)
            with self.assertRaisesRegex(ValueError, "未知软件包"):
                installer.install(("tmux",), DEVICE, folder)

    def test_missing_uploader_and_empty_wanted(self):
        installer = apk_offline.ApkOfflineInstaller(lambda *a: "", fetch=fake_fetch)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                installer.install((), DEVICE, folder)
            with self.assertRaises(ValueError):
                installer.install(("tmux",), DEVICE, folder)


if __name__ == "__main__":
    unittest.main()
