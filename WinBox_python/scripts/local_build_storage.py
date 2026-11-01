"""\u53d1\u5e03\u6210\u529f\u540e\u56de\u6536\u672c\u5730\u4e34\u65f6\u8f7d\u8377\uff0c\u4fdd\u7559\u5c0f\u578b\u5ba1\u8ba1\u8bb0\u5f55\u3002"""
import json
import os
from pathlib import Path
import re
import shutil
import stat

_JOB = re.compile(r'(?:\d+(?:\.\d+)+(?:_[A-Za-z]+)?_[0-9a-f]{12}|resources_\d+(?:\.\d+)+(?:_[A-Za-z]+)?_\d+)')


def _plain_tree(path, root):
    """\u5220\u9664\u524d\u68c0\u67e5\u8fb9\u754c\u548c\u91cd\u89e3\u6790\u70b9\uff0c\u4e0d\u8ddf\u968f\u94fe\u63a5\u3002"""
    if not path.exists():
        return 0
    root = root.resolve()
    if not path.resolve().is_relative_to(root) or path.resolve() == root:
        raise ValueError('Cleanup target escaped its build directory')
    for entry in (path, *path.parents):
        if entry == root.parent:
            break
        if entry.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Linked cleanup target')
    if path.is_file():
        return path.stat().st_size
    total = 0
    for base, dirs, files in os.walk(path, followlinks=False):
        for name in dirs + files:
            item = Path(base) / name
            info = item.lstat()
            if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError('Linked cleanup child')
            if name in files:
                total += info.st_size
    return total


def finalize_local_publication(root, job_path):
    """\u53ea\u5728\u516c\u7f51\u9a8c\u8bc1\u6210\u529f\u540e\u8c03\u7528\uff1b\u5931\u8d25\u548c\u51c6\u5907\u9636\u6bb5\u4e0d\u5220\u9664\u3002"""
    root = Path(root).resolve()
    build = root / 'build'
    staging = build / 'app-update-publish'
    job = Path(job_path)
    folder = job.parent
    if folder.parent != staging or job.name != 'publish-job.json' or not _JOB.fullmatch(folder.name):
        raise ValueError('Unrecognized publication staging directory')
    # Validate the complete selected set before removing the first byte.
    targets = [folder / 'blobs']
    backups = build / 'app-update-cleanup'
    if backups.is_dir():
        for session in backups.iterdir():
            if not session.is_dir() or session.is_symlink():
                continue
            audit = session / 'cleanup.json'
            if not audit.is_file():
                continue
            report = json.loads(audit.read_text(encoding='utf-8'))
            if report.get('status') == 'cleaned':
                targets.extend(session / name for name in ('files', 'blobs', 'catalog'))
    total = sum(_plain_tree(path, build) for path in targets)
    for path in targets:
        if path.exists():
            shutil.rmtree(path)
    marker = folder / 'local-cleanup.json'
    marker.write_text(json.dumps(dict(status='cleaned', reclaimed_bytes=total,
                                     note='Payload removed after public verification; manifests and jobs retained.'),
                                 indent=2), encoding='utf-8')
    return total
