"""旧字典缓存及已删除目标的自有输入、会话清理。"""

import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path

from modules.platform_services.owned_cache import checked_path, inventory, delete_inventory


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def cleanup_removed_targets(root, removed, retained, cancel, warn, protected=()):
    """名单成功提交且服务占有维护槽后调用，保留来源、结果及共享引用。"""
    root = Path(root)
    if not root.exists():
        return
    checked_path(root, root)
    hashes = {_key(t.hash_file) for t in retained if t.hash_file}
    sources = {_key(value) for t in (*removed, *retained)
               for value in (t.source, t.result_file) if value}
    sources.update(_key(value) for value in protected)
    folders = set()
    deadline = time.monotonic() + 30
    sessions = {}
    for path in root.iterdir():
        if cancel.is_set():
            raise InterruptedError("Target cache cleanup cancelled")
        if time.monotonic() >= deadline:
            raise TimeoutError("Target cache cleanup budget exceeded")
        match = re.fullmatch(r"session-([a-f0-9]{20})(?:-[1-9][0-9]*)?", path.name)
        if match:
            sessions.setdefault(match[1], []).append(path)
    for target in removed:
        if cancel.is_set():
            raise InterruptedError("Target cache cleanup cancelled")
        if time.monotonic() >= deadline:
            raise TimeoutError("Target cache cleanup budget exceeded")
        path = Path(target.hash_file)
        try:
            if not path.is_absolute() or _key(path) in hashes:
                continue
            if ".." in path.parts:
                raise ValueError("输入路径含上级跳转")
            existing = path
            while not existing.exists() and not existing.is_symlink():
                existing = existing.parent
            checked_path(Path(path.anchor), existing)
            # 与计划使用相同的路径身份；先取身份，之后才能移除输入。
            identity = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:20]
            for session in sessions.pop(identity, ()):
                entries = inventory(root, session, cancel, deadline)
                if any(_key(item) in hashes | sources for item, _info in entries):
                    raise ValueError(f"Referenced session retained: {session}")
                delete_inventory(root, entries, cancel, deadline)
            if (path.parent.parent == root
                    and re.fullmatch(r"import-[a-f0-9]{32}", path.parent.name)
                    and re.fullmatch(r"target-[0-9]{3,}(?:-[0-9]{4,})?\.22000", path.name)):
                if _key(path) not in sources and path.exists():
                    delete_inventory(root, inventory(root, path, cancel, deadline), cancel, deadline)
                folders.add(path.parent)
            else:
                warn(f"保留非程序生成的输入：{path}。如需删除请核对原始来源。", "warning")
        except (InterruptedError, TimeoutError):
            raise
        except (OSError, ValueError) as exc:
            warn(f"目标已移除，缓存清理未完成：{path}；{exc}。请检查路径和权限。", "warning")
    for folder in folders:
        try:
            if any(Path(t.hash_file).parent == folder for t in retained):
                continue
            entries = inventory(root, folder, cancel, deadline)
            files = [(p, s) for p, s in entries if stat.S_ISREG(s.st_mode)]
            for path, info in files:
                if re.fullmatch(r"target-[0-9]{3,}\.22000", path.name) and _key(path) not in sources:
                    delete_inventory(root, [(path, info)], cancel, deadline)
            if not any(folder.iterdir()):
                delete_inventory(root, inventory(root, folder, cancel, deadline), cancel, deadline)
            else:
                warn(f"保留导入目录中的原始来源或未登记文件：{folder}。请核对后处理。", "warning")
        except (InterruptedError, TimeoutError):
            raise
        except (OSError, ValueError) as exc:
            warn(f"保留导入目录：{folder}；{exc}。请核对剩余引用。", "warning")


def cleanup_finished_sessions(root, finished_targets, cancel, warn, retained=()):
    """清理已完成及更早的尝试；保护未完成目标、来源、结果和未来尝试。"""
    root = Path(root)
    if not root.exists():
        return
    checked_path(root, root)
    deadline = time.monotonic() + 30
    finished_targets, retained = tuple(finished_targets), tuple(retained)
    protected = {_key(value) for target in (*finished_targets, *retained)
                 for value in (target.hash_file, target.source, target.result_file) if value}
    unfinished = {_key(t.hash_file) for t in retained
                  if t.status not in {"cracked", "exhausted"} and t.hash_file}
    identities = {}
    for target in finished_targets:
        if not target.hash_file or _key(target.hash_file) in unfinished:
            continue
        try:
            identity = hashlib.sha256(str(Path(target.hash_file).resolve()).encode("utf-8")).hexdigest()[:20]
        except OSError:
            continue
        identities[identity] = max(identities.get(identity, 0), getattr(target, "attempt", 0))
    if not identities:
        return
    for count, path in enumerate(root.iterdir(), 1):
        if cancel.is_set():
            raise InterruptedError("Target cache cleanup cancelled")
        if time.monotonic() >= deadline or count > 20000:
            raise TimeoutError("Target cache cleanup budget exceeded")
        match = re.fullmatch(r"session-([a-f0-9]{20})(?:-([1-9][0-9]{0,9}))?", path.name)
        if not match or match[1] not in identities or int(match[2] or 0) > identities[match[1]]:
            continue
        try:
            entries = inventory(root, path, cancel, deadline)
            if any(_key(item) in protected for item, _info in entries):
                raise ValueError(f"Referenced session retained: {path}")
            delete_inventory(root, entries, cancel, deadline)
        except (InterruptedError, TimeoutError):
            raise
        except (OSError, ValueError) as exc:
            warn(f"已完成会话保留：{path}；{exc}。", "warning")


def cleanup_dictionary_cache(root, references, cancel, warn):
    """仅删除与旧 manifest 身份及文件元数据一致的展开副本。"""
    root = Path(root)
    if not root.exists():
        return
    checked_path(root, root)
    references = tuple(Path(p) for p in references)
    deadline = time.monotonic() + 30
    for folder in root.iterdir():
        try:
            if cancel.is_set():
                raise InterruptedError("Dictionary cache maintenance cancelled")
            if time.monotonic() >= deadline:
                raise TimeoutError("Dictionary cache maintenance budget exceeded")
            if any(_key(p) == _key(folder) or _key(p).startswith(_key(folder) + os.sep)
                   or _key(folder).startswith(_key(p) + os.sep) for p in references):
                raise ValueError("仍有显式来源引用，停止使用该来源后再清理")
            if re.fullmatch(r"\.prepare-[a-f0-9]{32}", folder.name):
                # 旧版中断提取的未提交事务尚无 manifest；只认原有 UUID 命名，
                # 仍执行整树链接检查及删除前身份复核。
                delete_inventory(root, inventory(root, folder, cancel, deadline), cancel, deadline)
                continue
            if not re.fullmatch(r"[a-f0-9]{64}", folder.name):
                raise ValueError("无法识别缓存所有权")
            entries = inventory(root, folder, cancel, deadline)
            manifest = folder / "manifest.json"
            info = checked_path(root, manifest)
            if info.st_size > 4 * 1024 * 1024:
                raise ValueError("缓存元数据超过上限")
            data = json.loads(manifest.read_text(encoding="utf-8"))
            source = data["source"]
            if (not isinstance(source, list) or len(source) != 3
                    or hashlib.sha256(repr(source).encode("utf-8")).hexdigest() != folder.name):
                raise ValueError("缓存来源身份不匹配")
            records = data["files"]
            expected = {manifest}
            for name, size, modified in records:
                path = folder / name
                path.relative_to(folder)
                info = checked_path(root, path)
                if not stat.S_ISREG(info.st_mode) or (info.st_size, info.st_mtime_ns) != (size, modified):
                    raise ValueError("缓存文件已被修改")
                expected.add(path)
            actual = {p for p, s in entries if stat.S_ISREG(s.st_mode)}
            if not records or actual != expected:
                raise ValueError("缓存含未登记文件，已保留")
            delete_inventory(root, entries, cancel, deadline)
        except (InterruptedError, TimeoutError):
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            warn(f"旧字典缓存保留：{folder}；{exc}。请核对来源和目录内容。", "warning")
