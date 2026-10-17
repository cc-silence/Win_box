"""路由器侧 apk 离线安装编排。

流程：PC 下载官方索引 ``packages.adb`` → 传到路由器固定目录并写仓库清单 →
路由器 ``apk --simulate`` 在本地仓库上算出依赖闭包（只读、不联网）→
PC 按闭包清单下载 ``.apk``（sha256 对照官方 sha256sums）→ 传回对应 feed 目录 →
路由器 ``apk add --allow-untrusted --repositories-file <本地清单>`` 本地安装 → 清理。

二进制索引不在 PC 侧解析；依赖闭包完全交给路由器自身的 apk 计算，避免猜测格式。
"""

from __future__ import annotations

from pathlib import Path

from . import apk_package_feed as feed
from .command_builder import quote_argument

REMOTE_ROOT = "/tmp/winbox-apk"
REPOS_FILE = REMOTE_ROOT + "/repos.list"
_FEEDS = ("target", "base", "packages", "luci")


class ApkOfflineInstaller:
    """用注入的远程执行/上传/下载回调完成 apk 离线安装；自身不直接连设备。"""

    def __init__(self, stage, tell=None, uploader=None, fetch=feed.fetch_bytes):
        """stage(command_name, command, timeout, label) -> stdout；uploader(local_path, remote_path)。"""
        self.stage = stage
        self.tell = tell or (lambda _text, _level: None)
        self.uploader = uploader
        self.fetch = fetch

    def install(self, wanted, device, cache_dir, cancel_event=None):
        """安装 wanted（包名序列）；返回 apk 计划中的 (name, version) 列表。"""
        wanted = tuple(str(name) for name in wanted)
        if not wanted:
            raise ValueError("没有需要安装的 apk 依赖。")
        if self.uploader is None:
            raise ValueError("缺少向路由器传文件的通道，未执行 apk 安装。")
        profile = feed.normalize_apk_profile(
            getattr(device, "version", ""),
            getattr(device, "package_architecture", ""),
            getattr(device, "package_manager", ""))
        target = str(getattr(device, "target", "") or "")
        root = Path(cache_dir)
        (root / "indexes").mkdir(parents=True, exist_ok=True)
        (root / "apk").mkdir(parents=True, exist_ok=True)

        self.tell("正在下载 apk 索引…", "info")
        adb_files = feed.download_adb_files(self.fetch, profile, target, cancel_event)
        try:
            self._upload_indexes(adb_files, root)
            self._write_repos_file(adb_files)
            planned = self._simulate(wanted)
            merged = feed.merge_index(self.fetch, profile, cancel_event, require_complete=True)
            packages = self._resolve(planned, merged)
            sums = feed.fetch_sha256sums(self.fetch, profile, cancel_event)
            paths = feed.download_apk_packages(packages, sums, root / "apk", fetch=self.fetch,
                                               cancel_event=cancel_event, message=self.tell)
            self._upload_packages(packages, paths)
            self._install(wanted)
        finally:
            self._cleanup()
        return planned

    @staticmethod
    def _feed_dir(feed_name):
        """feed 名只允许固定集合，避免拼接出越界路径。"""
        if feed_name not in _FEEDS:
            raise ValueError(f"未知 apk 源类别：{feed_name}。")
        return REMOTE_ROOT + "/" + feed_name

    def _upload_indexes(self, adb_files, root):
        for feed_name, blob in adb_files.items():
            directory = self._feed_dir(feed_name)
            local = root / "indexes" / feed_name / "packages.adb"
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(blob)
            self.stage("apk_mkdir", "mkdir -p " + quote_argument(directory), 30, "准备 apk 索引目录")
            self.tell(f"正在上传 {feed_name} 索引…", "info")
            self.uploader(str(local), directory + "/packages.adb")

    def _write_repos_file(self, adb_files):
        paths = [self._feed_dir(feed_name) + "/packages.adb" for feed_name in adb_files]
        command = ("printf '%s\\n' " + " ".join(quote_argument(path) for path in paths)
                   + " > " + quote_argument(REPOS_FILE))
        self.stage("apk_repos", command, 30, "写入 apk 仓库清单")

    def _simulate(self, wanted):
        command = ("apk add --simulate --allow-untrusted --repositories-file "
                   + quote_argument(REPOS_FILE) + " "
                   + " ".join(quote_argument(name) for name in wanted))
        self.tell("正在计算 apk 依赖…", "info")
        output = self.stage("apk_simulate_plan", command, 180, "模拟 apk 安装计划")
        return feed.parse_simulate_plan(output)

    @staticmethod
    def _resolve(planned, merged):
        packages = []
        for name, _version in planned:
            package = merged.get(name)
            if package is None:
                raise ValueError(f"apk 安装计划包含未知软件包：{name}。")
            packages.append(package)
        return packages

    def _upload_packages(self, packages, paths):
        directories = set()
        for package, path in zip(packages, paths):
            directory = self._feed_dir(package.feed)
            if directory not in directories:
                self.stage("apk_mkdir", "mkdir -p " + quote_argument(directory), 30, "准备 apk 目录")
                directories.add(directory)
            self.tell(f"正在传输 {package.filename}…", "info")
            self.uploader(str(path), directory + "/" + package.filename)

    def _install(self, wanted):
        command = ("apk add --allow-untrusted --repositories-file " + quote_argument(REPOS_FILE)
                   + " " + " ".join(quote_argument(name) for name in wanted))
        self.stage("apk_install", command, 600, "安装 apk 依赖")

    def _cleanup(self):
        try:
            self.stage("apk_cleanup", "rm -rf " + quote_argument(REMOTE_ROOT), 30, "清理 apk 临时目录")
        except Exception:
            pass
