"""PC 侧 OpenWrt 软件源解析与离线包缓存；不依赖 Qt，可单测。

路由器离线时，WinBox 在有网的电脑上按设备档案解析官方源索引，
只下载缺失的依赖闭包并校验 sha256，再由执行层传包安装。
"""

import re

import hashlib
import urllib.request
import urllib.error
from dataclasses import dataclass
from pathlib import Path
from functools import wraps
from threading import RLock, local
import logging
import inspect

from .dependency_resolution import InstalledPackages, resolve_packages

from modules.platform_services.owned_cache import checked_path, delete_inventory

_cache_lock = RLock()
_cache_transaction = local()


def offline_cache_transaction(verified):
    """安装全程持有进程内缓存锁，仅复测成功时清理该事务实际取得的文件。"""
    def decorate(function):
        signature = inspect.signature(function)
        @wraps(function)
        def run(*args, **kwargs):
            arguments = signature.bind(*args, **kwargs).arguments
            tell = arguments.get("message")
            if not _cache_lock.acquire(blocking=False):
                raise RuntimeError("离线安装缓存正在使用，请等待另一安装任务结束后重试。")
            previous = getattr(_cache_transaction, "receipts", None)
            receipts = []
            _cache_transaction.receipts = receipts
            try:
                result = function(*args, **kwargs)
                if verified(result):
                    empty_candidates = set()
                    for root, path, info in receipts:
                        try:
                            delete_inventory(root, [(path, info)])
                            empty_candidates.update(((root, path.parent), (root, path.parent.parent)))
                        except (OSError, ValueError) as exc:
                            text = f"安装成功，缓存保留：{path}；{exc}。请核对文件占用与权限。"
                            logging.getLogger(__name__).warning(text)
                            if tell is not None:
                                tell(text, "warning")
                    # 全部包清理后再移除空层级，避免后续回执访问已删除的父目录。
                    for root, directory in sorted(empty_candidates, key=lambda item: len(item[1].parts), reverse=True):
                        try:
                            if directory != root and directory.exists():
                                checked_path(root, directory)
                                if not any(directory.iterdir()):
                                    directory.rmdir()
                        except (OSError, ValueError) as exc:
                            text = f"安装成功，空缓存目录保留：{directory}；{exc}。"
                            logging.getLogger(__name__).warning(text)
                            if tell is not None:
                                tell(text, "warning")
                return result
            finally:
                _cache_transaction.receipts = previous
                _cache_lock.release()
        return run
    return decorate


_FEEDS = ("base", "packages", "luci")
_MIRRORS = ("https://downloads.openwrt.org", "https://archive.openwrt.org")
_WANTED = ("lua", "libuci-lua", "libubus-lua", "luci-lib-jsonc")
_MAX_INDEX_BYTES = 8 * 1024 * 1024
_MAX_PACKAGE_BYTES = 16 * 1024 * 1024
_MAX_TOTAL_BYTES = 64 * 1024 * 1024
_SAFE_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*")
_SAFE_FILENAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\+\-]*\.ipk")
_SHA256 = re.compile(r"[a-fA-F0-9]{64}")


@dataclass(frozen=True)
class DeviceProfile:
    """已校验的设备档案；非法字符、SNAPSHOT、非 opkg 直接拒绝。"""

    release: str
    package_arch: str


@dataclass(frozen=True)
class FeedPackage:
    """索引中解析出的单个软件包；url 与 sha256 来自同一份索引快照。"""

    name: str
    version: str
    filename: str
    sha256: str
    size: int
    url: str
    depends: tuple = ()


def is_safe_filename(name):
    """离线包文件名白名单：无路径、无空格、无 shell 元字符的 .ipk。"""
    return bool(_SAFE_FILENAME.fullmatch(str(name or "")))


def default_cache_dir():
    """离线包本机缓存根；随系统可写目录，不进项目配置。"""
    import os
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.cache")
    return str(Path(base) / "WinBox" / "offline-signal-pkgs")


def normalize_profile(version, package_arch, package_manager):
    """校验设备档案；SNAPSHOT 源天天变，不支持离线装。"""
    release = str(version or "").strip()
    arch = str(package_arch or "").strip()
    if str(package_manager or "").strip() == "apk":
        raise ValueError("apk 设备已支持在线安装；本机代下载 APK 尚未适配，请恢复路由器联网后重试。未尝试安装 IPK。")
    if str(package_manager or "").strip() != "opkg":
        raise ValueError("WinBox 下载安装只支持 opkg 设备。")
    if not release or not arch:
        raise ValueError("设备版本或软件包架构信息不完整。")
    if "SNAPSHOT" in release.upper():
        raise ValueError("SNAPSHOT 版本软件源每日变化，不支持 WinBox 下载安装。")
    if not _SAFE_SEGMENT.fullmatch(release) or not _SAFE_SEGMENT.fullmatch(arch):
        raise ValueError("设备档案含不安全字符，已拒绝。")
    return DeviceProfile(release, arch)


def index_urls(profile):
    """按 feed 与镜像展开 Packages 索引地址；主源优先，归档兜底。"""
    urls = []
    for feed in _FEEDS:
        for mirror in _MIRRORS:
            urls.append((
                feed,
                f"{mirror}/releases/{profile.release}/packages/"
                f"{profile.package_arch}/{feed}/Packages",
            ))
    return urls


def parse_packages_index(text, base_url):
    """解析 Debian 风格索引；文件名与哈希非法直接丢弃该条。"""
    packages = {}
    provides = {}
    for stanza in str(text or "").split("\n\n"):
        fields = {}
        for line in stanza.splitlines():
            if line[:1] in (" ", "\t") or ":" not in line:
                continue
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
        name = fields.get("Package", "")
        filename = fields.get("Filename", "")
        sha256 = fields.get("SHA256sum", "")
        try:
            size = int(fields.get("Size", "0") or "0")
        except ValueError:
            continue
        if not name or not _SAFE_FILENAME.fullmatch(filename):
            continue
        if not _SHA256.fullmatch(sha256) or size <= 0 or size > _MAX_PACKAGE_BYTES:
            continue
        depends = []
        for chunk in fields.get("Depends", "").split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            if chunk not in depends:
                depends.append(chunk)
        packages[name] = FeedPackage(
            name, fields.get("Version", ""), filename,
            sha256.lower(), size, base_url.rsplit("/", 1)[0] + "/" + filename,
            tuple(depends),
        )
        for chunk in fields.get("Provides", "").split(","):
            provided = chunk.strip().split(" ")[0].strip()
            if provided and provided not in packages:
                provides.setdefault(provided, name)
    for provided, name in provides.items():
        packages.setdefault(provided, packages[name])
    return packages


def parse_installed(text):
    """保留已装包名和版本，不再只按名称判定依赖齐全。"""
    versions = {}
    for line in str(text or "").splitlines():
        name, separator, version = line.partition(" - ")
        name = name.strip()
        if _SAFE_SEGMENT.fullmatch(name):
            versions[name] = version.strip() if separator else ""
    return InstalledPackages(versions)


def resolve_closure(index, wanted=_WANTED, installed=frozenset(), version_check=None):
    """核对候选依赖和版本，安装顺序为依赖优先。"""
    return resolve_packages(index, wanted, installed, version_check)


def fetch_bytes(url, timeout=60, cancel_event=None, limit=_MAX_INDEX_BYTES):
    """拉取远程文件；分块限长，取消事件置位即停。"""
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("下载已取消。")
    request = urllib.request.Request(url, headers={"User-Agent": "WinBox-offline/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if getattr(response, "status", 200) != 200:
                raise RuntimeError(f"下载失败：HTTP {getattr(response, 'status', '?')}。")
            chunks = []
            received = 0
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("下载已取消。")
                block = response.read(256 * 1024)
                if not block:
                    break
                received += len(block)
                if received > limit:
                    raise RuntimeError("下载内容超过上限，已中止。")
                chunks.append(block)
            return b"".join(chunks)
    except urllib.error.URLError as exc:
        raise RuntimeError(f"下载失败：{exc.reason}。") from None


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("下载已取消。")


def fetch_index(profile, fetch=fetch_bytes, cancel_event=None, *, feeds=_FEEDS, require_complete=False):
    """按指定 feed 合并索引；严格模式不把源读取失败当作没有软件包。"""
    merged = {}
    if not feeds or any(feed not in _FEEDS for feed in feeds):
        raise ValueError("软件源类别无效。")
    for feed in feeds:
        loaded = False
        errors = []
        for mirror in _MIRRORS:
            _check_cancel(cancel_event)
            url = (
                f"{mirror}/releases/{profile.release}/packages/"
                f"{profile.package_arch}/{feed}/Packages"
            )
            try:
                raw = fetch(url, timeout=60, cancel_event=cancel_event,
                            limit=_MAX_INDEX_BYTES)
            except RuntimeError as exc:
                _check_cancel(cancel_event)
                errors.append(str(exc))
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                errors.append("索引不是有效 UTF-8 文本")
                continue
            parsed = parse_packages_index(text, url)
            if require_complete and not parsed:
                errors.append("索引为空或格式无效")
                continue
            for name, package in parsed.items():
                merged.setdefault(name, package)
            loaded = True
            break
        if require_complete and not loaded:
            raise RuntimeError(f"未能完整读取 OpenWrt {profile.release} / {profile.package_arch} 的 {feed} 官方源，无法判断兼容包是否存在；请检查电脑网络后重新检查。"
                               + " 原因：" + "；".join(errors))
    return merged


def download_profile_packages(profile, installed, cache_dir, fetch=fetch_bytes,
                               cancel_event=None, wanted=_WANTED, message=None, version_check=None):
    """解析缺失闭包并下载验收入缓存；返回依赖优先的本地路径列表。

    message 为播报回调 (text, level)；无回调时静默，逻辑不变。
    """
    tell = message or (lambda _text, _level: None)
    tell("正在解析软件源…", "info")
    index = fetch_index(profile, fetch, cancel_event)
    missing = resolve_closure(
        index, [package for package in wanted if package not in installed],
        installed, version_check)
    total = sum(package.size for package in missing)
    if total > _MAX_TOTAL_BYTES:
        raise RuntimeError("待下载超过 64MB 上限，已中止。")
    if missing:
        tell(f"需下载 {len(missing)} 个包，共约 {max(1, total // 1024)} KB。", "info")
    else:
        tell("安装包均已缓存，无需下载。", "info")
    root = Path(cache_dir) / profile.release / profile.package_arch
    existing = root
    while not existing.exists():
        existing = existing.parent
    checked_path(existing, existing)
    root.mkdir(parents=True, exist_ok=True)
    checked_path(Path(cache_dir), root)
    paths = []
    total_count = len(missing)
    for position, package in enumerate(missing, start=1):
        _check_cancel(cancel_event)
        target = root / package.filename
        if target.exists() or target.is_symlink():
            checked_path(Path(cache_dir), target)
        if _valid_cached(target, package):
            tell(f"{package.name} 已缓存，跳过下载。", "info")
        else:
            tell(f"正在下载 {package.name}（第 {position}/{total_count} 个，"
                 f"约 {max(1, package.size // 1024)} KB）…", "info")
            raw = fetch(package.url, timeout=120, cancel_event=cancel_event,
                        limit=_MAX_PACKAGE_BYTES)
            target.write_bytes(raw)
            if not _valid_cached(target, package):
                target.unlink(missing_ok=True)
                raise RuntimeError(f"安装包校验失败：{package.filename}。")
            tell(f"{package.name} 下载完成。", "success")
        paths.append(target)
        receipts = getattr(_cache_transaction, "receipts", None)
        if receipts is not None:
            receipts.append((Path(cache_dir), target, checked_path(Path(cache_dir), target)))
    return paths


def _valid_cached(path, package):
    """缓存命中必须大小与 sha256 双对，否则视为未命中。"""
    try:
        if not path.is_file() or path.stat().st_size != package.size:
            return False
        digest = hashlib.sha256(path.read_bytes()).hexdigest().lower()
        return digest == package.sha256
    except OSError:
        return False
