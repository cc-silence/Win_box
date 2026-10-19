"""信号管理专用内置包库：只读匹配、依赖计划和字节校验。"""
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
from .signal_commands import SIGNAL_PACKAGES
from .signal_package_feed import FeedPackage, is_safe_filename
from .dependency_resolution import resolve_packages


class SignalBundleUnavailable(ValueError):
    """内置包不适用；可在任何安装之前回退到联网流程。"""


class SignalBundleRepository:
    """共享包按内容去重；资源不写入缓存、不被任务清理。"""
    def __init__(self, root=None):
        if root is None:
            from modules.config_manager import BASE_DIR
            root = Path(BASE_DIR) / 'bin' / 'openwrt_signal'
        self.root = Path(root)

    @staticmethod
    def _cancel(event):
        if event is not None and event.is_set():
            raise InterruptedError('信号依赖安装已取消。')

    def _catalog(self):
        path = self.root / 'catalog.json'
        try:
            if path.is_symlink() or path.stat().st_size > 512 * 1024:
                raise ValueError('Invalid catalog file')
            data = json.loads(path.read_text(encoding='utf-8'))
            if data.get('schema_version') != 1 or data.get('purpose') != 'signal-management':
                raise ValueError('Invalid catalog schema')
            profiles = data['profiles']
            if not isinstance(profiles,list) or not 1 <= len(profiles) <= 32:
                raise ValueError('Invalid profile list')
            keys = set()
            for profile in profiles:
                key = (profile['version'], profile['architecture'])
                if key in keys or profile.get('package_manager') != 'opkg' or tuple(profile.get('roots',())) != SIGNAL_PACKAGES:
                    raise ValueError('Invalid or duplicate signal profile')
                keys.add(key)
            return profiles
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            raise SignalBundleUnavailable('内置信号包清单缺失或无效：' + type(exc).__name__) from None

    def _records(self, profile):
        records = {}; paths = {}
        try:
            rows = profile['packages']
            if not isinstance(rows,list) or not 4 <= len(rows) <= 32:
                raise ValueError('Invalid signal package count')
            for row in rows:
                name = row['name']; sha = row['sha256']; size = row['size']
                relative = Path(row['blob'])
                if (name in records or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9+_.-]*', name)
                        or name == 'kernel' or name.startswith('kmod-')
                        or not re.fullmatch(r'[0-9a-f]{64}', sha)
                        or type(size) is not int or not 0 < size <= 16 * 1024 * 1024
                        or not is_safe_filename(row['filename'])
                        or row['architecture'] not in (profile['architecture'], 'all')
                        or len(relative.parts) != 3 or relative.parts[:2] != ('objects',sha)
                        or not is_safe_filename(relative.name)):
                    raise ValueError('Invalid package record')
                source = urlsplit(row['url'])
                if (source.scheme != 'https' or source.netloc not in ('downloads.openwrt.org','archive.openwrt.org')
                        or not source.path.startswith('/releases/'+profile['version']+'/packages/'+profile['architecture']+'/')):
                    raise ValueError('Invalid official package source')
                dependencies = row.get('depends',[])
                if not isinstance(dependencies,list) or len(dependencies)>32 or not all(isinstance(x,str) and len(x)<512 for x in dependencies):
                    raise ValueError('Invalid dependencies')
                records[name] = FeedPackage(name,row['version'],row['filename'],sha,size,row['url'],tuple(dependencies))
                paths[name] = self.root / relative
            if not set(SIGNAL_PACKAGES).issubset(records):
                raise ValueError('Missing signal roots')
            return records, paths
        except (TypeError, KeyError, ValueError) as exc:
            raise SignalBundleUnavailable('内置信号包记录无效：' + type(exc).__name__) from None

    def _verify(self, path, package, cancel_event=None):
        try:
            resolved = path.resolve()
            if (self.root.resolve() not in resolved.parents or path.is_symlink()
                    or any(part.is_symlink() for part in path.parents if part != self.root.parent)
                    or not path.is_file() or path.stat().st_size != package.size):
                raise ValueError('Missing or unsafe package file')
            digest = hashlib.sha256()
            with path.open('rb') as stream:
                while True:
                    self._cancel(cancel_event)
                    block = stream.read(65536)
                    if not block:break
                    digest.update(block)
            if digest.hexdigest() != package.sha256:
                raise ValueError('SHA256 mismatch')
        except (OSError, ValueError) as exc:
            raise SignalBundleUnavailable('内置包缺失或校验失败：' + package.filename) from exc

    def matches(self, device):
        """仅匹配固件身份，不探测路由器或预先加载包文件。"""
        if getattr(device,'distribution','') != 'OpenWrt' or getattr(device,'package_manager','') != 'opkg':
            return False
        return any(p['version']==getattr(device,'version','') and p['architecture']==getattr(device,'package_architecture','') for p in self._catalog())

    def select(self, device, installed, version_check=None, cancel_event=None):
        """仅官方 OpenWrt 同版本/架构匹配；已装包不升降级。"""
        self._cancel(cancel_event)
        if getattr(device,'distribution','') != 'OpenWrt' or getattr(device,'package_manager','') != 'opkg':
            raise SignalBundleUnavailable('固件来源或包管理器不匹配')
        profile = next((p for p in self._catalog() if p['version']==getattr(device,'version','')
                        and p['architecture']==getattr(device,'package_architecture','')),None)
        if profile is None:
            raise SignalBundleUnavailable('未内置当前版本和架构的信号依赖')
        records, paths = self._records(profile)
        try:
            missing = resolve_packages(records, SIGNAL_PACKAGES, installed, version_check)
        except ValueError as exc:
            raise SignalBundleUnavailable(str(exc)) from None
        if not missing:
            raise SignalBundleUnavailable('内置包无可新装项，需检查已有组件状态')
        result=[]
        for package in missing:
            self._verify(paths[package.name],package,cancel_event)
            result.append(paths[package.name])
        return tuple(result)

    def verify_all(self):
        """发布前全量校验；同一文件只计算一次。"""
        seen={}; profiles=self._catalog()
        for profile in profiles:
            records, paths = self._records(profile)
            for name, package in records.items():
                previous=seen.get(package.sha256)
                if previous is not None:
                    if previous[0] != paths[name] or previous[1] != package.size:
                        raise SignalBundleUnavailable('Inconsistent shared object')
                    continue
                self._verify(paths[name],package)
                seen[package.sha256]=(paths[name],package.size)
        expected={value[0].resolve() for value in seen.values()} | {(self.root/'catalog.json').resolve()}
        actual={path.resolve() for path in self.root.rglob('*') if path.is_file()}
        if actual != expected:
            raise SignalBundleUnavailable('Unlisted or missing signal package object')
        return dict(profiles=len(profiles),files=len(seen),bytes=sum(v[1] for v in seen.values()))
