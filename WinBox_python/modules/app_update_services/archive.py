"""将验证后的安装生成干净的主机模式副本，不改原配置。"""
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import time
import uuid
import zipfile
from configparser import ConfigParser
from datetime import datetime
from pathlib import Path
from .catalog import BASELINE
from .planner import safe_target
from modules.config_services.config_store import ConfigPair, user_config_dir, now_ms
from modules.config_services.portable_profile import PROFILE_FILE

CONFIG_FILES = ('settings.ini', 'download.ini', 'app_update.json', 'software_items.json',
                'update_settings.json', 'proxy_config.json', 'quick_settings.json',
                'command_items.json', 'shortcut_files.json')
MAX_CONFIG_BYTES = 16 * 1024 * 1024


def _config_snapshot(root):
    """取最新有效配置，只在副本内打开主机模式并分配独立身份。"""
    snapshot = {}
    primary = user_config_dir(root)
    for name in CONFIG_FILES:
        mirror = root / 'config' / name
        for base, path in ((primary, primary / name), (root / 'config', mirror)):
            cursor = path
            while cursor != base.parent:
                if cursor.is_symlink() or (cursor.exists() and getattr(cursor.stat(), 'st_file_attributes', 0) & 0x400):
                    raise ValueError('Linked archive configuration: ' + name)
                cursor = cursor.parent
            if path.exists() and (not path.is_file() or path.stat().st_size > MAX_CONFIG_BYTES):
                raise ValueError('Unsafe or oversized configuration: ' + name)
        # The update channel belongs to this installation, rather than a shared user profile.
        pair = ConfigPair(mirror if name == 'app_update.json' else primary / name, mirror)
        if name.endswith('.ini'):
            text = pair.read_newest_ini_text()
            if text is not None:
                snapshot['config/' + name] = text.encode('utf-8')
        else:
            data = pair.read_newest_json()
            if data is not None:
                snapshot['config/' + name] = json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')
    if sum(map(len, snapshot.values())) > 32 * 1024 * 1024:
        raise ValueError('Archive configuration snapshot is too large')
    settings = ConfigParser()
    settings.read_string(snapshot.get('config/settings.ini', b'').decode('utf-8'))
    if not settings.has_section('ui'):
        settings.add_section('ui')
    settings.set('ui', 'host_mode', 'true')
    if not settings.has_section('winbox_meta'):
        settings.add_section('winbox_meta')
    settings.set('winbox_meta', 'last_write_ms', str(now_ms()))
    settings.set('winbox_meta', 'schema_version', '1')
    buffer = io.StringIO(); settings.write(buffer)
    snapshot['config/settings.ini'] = buffer.getvalue().encode('utf-8')
    snapshot['config/' + PROFILE_FILE] = json.dumps({'schema': 1, 'id': str(uuid.uuid4())}).encode('ascii')
    return snapshot


def create_desktop_archive(root, catalog, desktop, progress=lambda *_: None, cancel=lambda: False, timeout=600):
    """在后台流式压缩并校验；成功返回 ZIP 路径，失败清理本次临时文件。"""
    root = Path(root).resolve(); desktop = Path(desktop).resolve()
    if not desktop.is_dir():
        raise FileNotFoundError('Desktop folder is unavailable: ' + str(desktop))
    version = catalog['version']
    if not re.fullmatch(r'[0-9A-Za-z_.-]{1,64}', version):
        raise ValueError('Unsafe archive version')
    deadline = time.monotonic() + timeout
    last_progress = [0.0]
    def report(phase, done, total):
        current = time.monotonic()
        if done == 0 or done == total or current - last_progress[0] >= 0.1:
            last_progress[0] = current
            progress(phase, done, total)
    def check():
        if cancel(): raise InterruptedError('Archive cancelled')
        if time.monotonic() >= deadline: raise TimeoutError('Archive deadline exceeded')
    entries = {}
    for entry in catalog['files']:
        target = safe_target(root, entry['path'])
        if not target.is_file() or target.stat().st_size != entry['size']:
            raise ValueError('Installed resource is missing or damaged: ' + entry['path'])
        entries[entry['path']] = (target, entry['sha256'])
    # Keep user-added scripts, themes and icons, but never include downloads or runtime caches.
    for directory in ('user_scripts', 'themes', 'images'):
        folder = root / directory
        if not folder.exists(): continue
        for path in folder.rglob('*'):
            check()
            relative = path.relative_to(root).as_posix()
            if path.is_symlink() or getattr(path.stat(), 'st_file_attributes', 0) & 0x400:
                raise ValueError('Linked archive resource: ' + relative)
            if not path.is_file() or any(part in {'__pycache__', '.git', '.pytest_cache', '.mypy_cache'} for part in path.parts) or path.suffix.lower() in {'.pyc', '.tmp', '.part', '.bak', '.log'}:
                continue
            if relative not in entries: entries[relative] = (safe_target(root, relative), None)
            if len(entries) > 16000: raise ValueError('Too many archive resources')
    snapshot = _config_snapshot(root)
    snapshot[BASELINE] = json.dumps({'version': version, 'resource_revision': catalog.get('resource_revision', 0),
                                   'files': [{k: e[k] for k in ('path', 'sha256', 'size')} for e in catalog['files']]}).encode('utf-8')
    size = sum(p.stat().st_size for p, _ in entries.values()) + sum(map(len, snapshot.values()))
    if size > 4 * 1024**3 or shutil.disk_usage(desktop).free < size + 64 * 1024**2:
        raise ValueError('Not enough desktop disk space for the archive')
    name = 'WinBox_v' + version + '_' + datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:6] + '.zip'
    destination = desktop / name
    descriptor, temporary_name = tempfile.mkstemp(prefix='.' + name + '.', suffix='.part', dir=desktop)
    os.close(descriptor); temporary = Path(temporary_name)
    total = len(entries) + len(snapshot); done = 0
    try:
        report('archiving', 0, total)
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            for relative, (path, expected) in entries.items():
                check(); digest = hashlib.sha256(); before = path.stat()
                with path.open('rb') as source, archive.open('WinBox/' + relative, 'w', force_zip64=True) as target:
                    while True:
                        check(); block = source.read(1024 * 1024)
                        if not block: break
                        digest.update(block); target.write(block)
                after = path.stat()
                if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or (expected and digest.hexdigest() != expected):
                    raise ValueError('Archive resource changed or is damaged: ' + relative)
                done += 1; report('archiving', done, total)
            for relative, data in snapshot.items():
                check(); archive.writestr('WinBox/' + relative, data)
                done += 1; report('archiving', done, total)
        report('archive_checking', 0, total)
        with zipfile.ZipFile(temporary) as archive:
            for index, item in enumerate(archive.infolist(), 1):
                with archive.open(item) as source:
                    while True:
                        check()
                        if not source.read(1024 * 1024): break
                report('archive_checking', index, total)
        check(); temporary.rename(destination)
        return destination
    finally:
        temporary.unlink(missing_ok=True)
