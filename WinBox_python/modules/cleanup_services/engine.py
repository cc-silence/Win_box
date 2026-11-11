"""清理执行层：Winapp2 路径适配、磁盘清单、去重和实际删除统计。"""
from contextlib import closing
import fnmatch
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time

from .catalog import SPECS
from modules.platform_services.cleanup_file_ops import delete_unchanged, within

class Cancelled(Exception):
    """用户取消；保留已执行的真实统计。"""

def guard(cancel, deadline):
    """每次文件操作前检查取消与任务期限，不创建额外轮询或定时任务。"""
    if cancel.is_set():
        raise Cancelled()
    if time.monotonic() > deadline:
        raise TimeoutError("清理任务超过 15 分钟，请缩小勾选范围后重试。")

def ordinary(st):
    """排除目录、重解析点和硬链接，只处理普通独立文件。"""
    return stat.S_ISREG(st.st_mode) and not (getattr(st, "st_file_attributes", 0) & 0x400) and st.st_nlink == 1

def linked(path):
    """扫描目录时不穿越任何重解析点，包括目录联接。"""
    s = os.lstat(path)
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s, "st_file_attributes", 0) & 0x400)

def expand_roots(pattern, variables, cancel, deadline):
    """展开审核路径中的环境变量和逐级通配符，不访问网络共享路径。"""
    names = {k.casefold(): str(v) for k, v in variables.items() if v}
    def replace(match):
        value = names.get(match[1].casefold())
        if not value:
            raise ValueError("缺少路径变量：" + match[1])
        return value
    path = re.sub(r"%([^%]+)%", replace, pattern)
    if not os.path.isabs(path) or path.startswith(("\\\\", "//")):
        raise ValueError("清理路径不是本地绝对路径")
    parts = Path(path).parts
    def visit(base, remaining):
        guard(cancel, deadline)
        if linked(base):
            return
        if not remaining:
            if os.path.isdir(base):
                yield os.path.abspath(base)
            return
        part, *rest = remaining
        if "*" in part or "?" in part:
            try:
                with os.scandir(base) as entries:
                    for entry in entries:
                        guard(cancel, deadline)
                        if fnmatch.fnmatchcase(entry.name.casefold(), part.casefold()) and entry.is_dir(follow_symlinks=False):
                            yield from visit(entry.path, rest)
            except FileNotFoundError:
                return
        else:
            try:
                yield from visit(os.path.join(base, part), rest)
            except FileNotFoundError:
                return
    yield from visit(parts[0], parts[1:])

def walk_files(root, recursive, patterns, protected, cancel, deadline, on_error, on_visit=None):
    """流式遍历目录，保护路径只标准化一次；回调报告当前文件夹和检查数。"""
    boundaries = tuple(os.path.abspath(p).casefold() for p in protected)
    prefixes = tuple(p if p.endswith(os.sep) else p + os.sep for p in boundaries)
    patterns = tuple(p.casefold() for p in patterns)

    def is_protected(path):
        normalized = os.path.abspath(path).casefold()
        return normalized in boundaries or normalized.startswith(prefixes)

    def visit(folder):
        guard(cancel, deadline)
        if on_visit:
            on_visit(folder, 0)
        try:
            if is_protected(folder) or linked(folder):
                return
            with os.scandir(folder) as entries:
                for entry in entries:
                    guard(cancel, deadline)
                    if on_visit:
                        on_visit(folder, 1)
                    try:
                        if is_protected(entry.path):
                            continue
                        info = entry.stat(follow_symlinks=False)
                        if getattr(info, "st_file_attributes", 0) & 0x400 or stat.S_ISLNK(info.st_mode):
                            continue
                        if recursive and stat.S_ISDIR(info.st_mode):
                            yield from visit(entry.path)
                        elif stat.S_ISREG(info.st_mode) and any(fnmatch.fnmatchcase(entry.name.casefold(), pattern) for pattern in patterns):
                            # Windows 的目录元数据不含完整身份，保留文件 ID 和硬链接数校验。
                            full = os.stat(entry.path, follow_symlinks=False)
                            if ordinary(full):
                                yield entry.path, full
                    except OSError as exc:
                        on_error(exc)
        except OSError as exc:
            on_error(exc)

    yield from visit(root)

class CleanupEngine:
    """由单个后台任务使用；清单存在临时 SQLite 中，关闭时回收，不常驻文件缓存。"""
    def __init__(self, rules, variables, protected=(), process_check=None, system=None, custom_roots=(), file_policies=None, selected_keys=None):
        self.system = system
        self.selected_keys = None if selected_keys is None else frozenset(selected_keys)
        self.system_snapshots = {}
        self.rules = rules
        self.variables = variables
        self.protected = tuple(map(str, protected))
        self.custom_roots = tuple(map(str, custom_roots))
        self.file_policies = dict(file_policies or {})
        self.process_check = process_check or (lambda names: False)
        self.directory = tempfile.TemporaryDirectory(prefix="WinBox-cleanup-")
        self.db_path = Path(self.directory.name) / "manifest.sqlite"
        self.stats = {}
        self.complete = False

    def _category_protection(self, key):
        """仅对用户指定的缓存子目录放行，系统和凭据目录仍受保护。"""
        protected = self.protected
        if key in self.file_policies:
            protected = self.file_policies[key].protected(self)
        if key == "custom_paths" and self.custom_roots:
            from .custom_paths import hard_protected_paths, validate_directory
            for root in self.custom_roots:
                validate_directory(root, containers=self.protected)
            protected = tuple(p for p in protected if not any(within(root, p) for root in self.custom_roots))
            protected += tuple(map(str, hard_protected_paths()))
        return protected + (self.directory.name,)

    def close(self):
        """所有后台操作收尾后释放磁盘清单；不能在扫描仍运行时调用。"""
        self.directory.cleanup()

    def _connect(self):
        db = sqlite3.connect(self.db_path)
        db.execute("PRAGMA cache_size=-1024")
        return db

    def scan(self, cancel, report):
        """只扫描，发出分类统计和当前阶段；取消或失败的清单不可进入清理。"""
        self.complete = False
        known = {spec.key for spec in SPECS}
        if self.selected_keys is not None and not self.selected_keys.issubset(known):
            raise ValueError("扫描项目无效，请重新选择。")
        specs = tuple(spec for spec in SPECS if self.selected_keys is None or spec.key in self.selected_keys)
        self.stats = {spec.key: dict(key=spec.key, count=0, size=0, excluded=0, errors=0,
                      pending=True, state="未勾选，未扫描", detail="") for spec in SPECS}
        self.system_snapshots.clear()
        deadline = time.monotonic() + 900
        protected = self.protected + (self.directory.name,)
        with closing(self._connect()) as db:
            db.execute("DROP TABLE IF EXISTS files")
            # 身份编号和纳秒时间按十进制文本无损保存，避免 SQLite 有符号 64 位整数截断。
            db.execute("CREATE TABLE files (path TEXT PRIMARY KEY COLLATE NOCASE, category TEXT, root TEXT, device TEXT, inode TEXT, size INTEGER, modified TEXT)")
            for index, spec in enumerate(specs):
                guard(cancel, deadline)
                protected = self._category_protection(spec.key)
                item = dict(key=spec.key, count=0, size=0, excluded=0, errors=0, state="扫描中", detail="")
                self.stats[spec.key] = item
                report(dict(stage="scan", completed=index, total=len(specs), item=dict(item), title=spec.title))
                if spec.processes and self.process_check(spec.processes):
                    item.update(blocked=True, state="已跳过：后台进程仍在运行", detail="即使软件窗口关闭，也可能仍有后台进程；本项尚未扫描，不代表没有缓存。")
                elif spec.kind != "files":
                    try:
                        if self.system is None:
                            item.update(state="此环境未启用系统适配", detail=spec.hint)
                        else:
                            item.update(self.system.scan(spec, self, cancel, deadline))
                    except (OSError, ValueError) as exc:
                        item.update(errors=1, state="未能检查", detail=str(exc))
                else:
                    cutoff = time.time_ns() - spec.age_days * 86400 * 1000000000
                    def on_error(exc):
                        item["errors"] += 1
                        item["detail"] = "部分路径无法读取：" + str(exc)
                    policy = self.file_policies.get(spec.key)
                    rules = self.rules[spec.key]
                    if policy:
                        try:
                            rules = policy.prepare(self, cancel, deadline)
                            protected = self._category_protection(spec.key)
                        except (OSError, ValueError) as exc:
                            on_error(exc)
                            rules = ()
                    checked = 0
                    last_report = float('-inf')
                    inserted = 0
                    def on_visit(folder, count):
                        # 由真实遍历触发，限频避免后台信号挤占界面队列。
                        nonlocal checked, last_report
                        checked += count
                        now = time.monotonic()
                        if now - last_report >= 0.15:
                            report(dict(stage="scan", completed=index, total=len(specs), item=dict(item),
                                        title=spec.title, folder=folder, checked=checked))
                            last_report = now
                    for rule in rules:
                        try:
                            for root in expand_roots(rule.path, self.variables, cancel, deadline):
                                if any(within(root, p) for p in protected):
                                    continue
                                try:
                                    for path, s in walk_files(root, rule.recursive, rule.patterns, protected, cancel, deadline, on_error, on_visit=on_visit):
                                        if policy and not policy.accepts(path, root):
                                            item["excluded"] += 1
                                            continue
                                        if spec.age_days and max(s.st_mtime_ns, s.st_ctime_ns) > cutoff:
                                            item["excluded"] += 1
                                            continue
                                        cursor = db.execute("INSERT OR IGNORE INTO files VALUES (?,?,?,?,?,?,?)",
                                            (path, spec.key, root, str(s.st_dev), str(s.st_ino), s.st_size, str(s.st_mtime_ns)))
                                        if cursor.rowcount:
                                            item["count"] += 1
                                            item["size"] += s.st_size
                                            inserted += 1
                                            if inserted % 4096 == 0:
                                                db.commit()
                                except OSError as exc:
                                    item["errors"] += 1
                                    item["detail"] = "部分路径无法读取：" + str(exc)
                        except (OSError, ValueError) as exc:
                            item["errors"] += 1
                            item["detail"] = "路径不可用：" + str(exc)
                    if not item.get("pending"):
                        item["state"] = "可清理" if item["count"] else "未发现可清理文件"
                    if item["errors"]:
                        item["state"] += "（部分未读取）"
                db.commit()
                report(dict(stage="scan", completed=index+1, total=len(specs), item=dict(item), title=spec.title))
        self.complete = True
        return dict(self.stats)

    def clean(self, keys, cancel, report):
        """清理已扫描且明确勾选的分类，身份变化、占用或无权限的文件保留。"""
        if not self.complete:
            raise ValueError("请先完成扫描，再选择清理项目。")
        selected = set(keys)
        if not selected or not selected.issubset(self.stats) or any(self.stats[key].get("pending") for key in selected):
            raise ValueError("清理项目无效，请重新扫描。")
        deadline = time.monotonic()+900
        result = dict(count=0, size=0, skipped=0, changed=0, processed=0, total=0, cancelled=False)
        self.last_result = result
        specs = {s.key: s for s in SPECS}
        protected = self.protected + (self.directory.name,)
        with closing(self._connect()) as db:
            for key in selected:
                result["total"] += db.execute("SELECT count(*) FROM files WHERE category=?", (key,)).fetchone()[0]
                if specs[key].kind != "files":
                    result["total"] += 1
            last_report = 0
            for key in sorted(selected):
                spec = specs[key]
                protected = self._category_protection(key)
                policy = self.file_policies.get(key)
                if policy:
                    policy.before_clean(self, cancel, deadline)
                if spec.kind != "files":
                    guard(cancel, deadline)
                    if self.system is None:
                        raise ValueError("该项目需由 Windows 评估，不能直接删除。")
                    report(dict(stage="clean", completed=0, total=0, title=spec.title, result=dict(result)))
                    try:
                        if spec.processes and self.process_check(spec.processes):
                            raise ValueError("软件正在运行，请先关闭后重新扫描。")
                        value = self.system.clean(spec, self, cancel, deadline)
                        result["count"] += value["count"]
                        result["size"] += value["size"]
                        if value.get("note"):
                            result["note"] = value["note"]
                        if value.get("cancelled"):
                            result["cancelled"] = True
                            raise Cancelled()
                    except (OSError, ValueError) as exc:
                        result["skipped"] += 1
                        result["last_skip"] = str(exc)
                    result["processed"] += 1
                    continue
                blocked = False
                checked_at = -1
                cursor = db.execute("SELECT path,root,device,inode,size,modified FROM files WHERE category=? ORDER BY path", (key,))
                for row in cursor:
                    guard(cancel, deadline)
                    path, root, device, inode, size, modified = row
                    expected = (int(device), int(inode), size, int(modified))
                    now = time.monotonic()
                    if spec.processes and now - checked_at > 0.5:
                        blocked = bool(self.process_check(spec.processes))
                        checked_at = now
                    try:
                        if blocked:
                            raise ValueError("软件正在运行，请关闭后重新扫描")
                        if policy and not policy.accepts(path, root):
                            raise ValueError("安装包任务或断点状态已变化，已跳过。")
                        result["size"] += delete_unchanged(path, root, expected, protected)
                        result["count"] += 1
                    except (OSError, ValueError) as exc:
                        result["skipped"] += 1
                        result["last_skip"] = str(exc)
                        if isinstance(exc, ValueError):
                            result["changed"] += 1
                    result["processed"] += 1
                    if now - last_report >= 0.05:
                        report(dict(stage="clean", completed=result["processed"], total=result["total"], title=spec.title, result=dict(result)))
                        last_report = now
            report(dict(stage="clean", completed=result["processed"], total=result["total"], title="清理完成", result=dict(result)))
        self.complete = False
        return result
