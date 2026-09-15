"""一级分组事务与文件夹导入准备；不改变计算会话身份。"""

import os
import stat
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from .background_job import CrackBackgroundJob
from .models import TargetGroup


def target_root_order(targets, groups, order=()):
    """按稳定身份补齐顶层顺序；旧快照先未分组、后显式组。"""
    roots = [t.target_id for t in targets if not t.group_id] + [g.group_id for g in groups]
    valid = set(roots)
    return tuple(dict.fromkeys(identity for identity in (*order, *roots) if identity in valid))


def ordered_targets(targets, groups, order):
    """按树的深度优先顺序展开执行队列，空组不产生目标。"""
    members = {g.group_id: [] for g in groups}
    leaves = {}
    for target in targets:
        if target.group_id:
            if target.group_id not in members:
                raise ValueError("目标引用了不存在的分组。")
            members[target.group_id].append(target)
        else:
            leaves[target.target_id] = target
    return tuple(t for identity in order for t in
                 ([leaves[identity]] if identity in leaves else members[identity]))


def unique_group_name(name, groups, exclude=""):
    """生成非空、大小写不重名的显示名称。"""
    base = str(name).strip()[:128]
    if not base:
        raise ValueError("分组名称不能为空。")
    used = {group.name.casefold() for group in groups if group.group_id != exclude}
    result, number = base, 2
    while result.casefold() in used:
        result = f"{base} ({number})"
        number += 1
    return result


def group_result_directory(directory, group_id, groups):
    """按当前组名创建结果子目录；安全名称碰撞时用稳定身份区分，不搬动旧文件。"""
    from collections import Counter
    from hashlib import sha256
    from pathlib import PureWindowsPath
    from modules.capture_services.openwrt.result_converter import safe_result_stem

    directory = Path(directory)
    if not group_id:
        return directory
    names = {}
    for group in groups:
        name = safe_result_stem(group.name, "").rstrip(". ") or "unknown"
        if PureWindowsPath(name).is_reserved() or name.split(".", 1)[0].upper() in {"CONIN$", "CONOUT$"}:
            name = "_" + name
        names[group.group_id] = name
    if group_id not in names:
        raise ValueError("目标分组不存在，请检查分组状态后重新保存结果。")
    counts = Counter(name.casefold() for name in names.values())
    used = {name.casefold() for name in names.values()}
    for identity in sorted(names):
        name = names[identity]
        if counts[name.casefold()] > 1:
            suffix = sha256(identity.encode("utf-8")).hexdigest()[:12]
            candidate = f"{name}-{suffix}"
            number = 2
            while candidate.casefold() in used:
                candidate = f"{name}-{suffix}-{number}"
                number += 1
            names[identity] = candidate
            used.add(candidate.casefold())
    path = directory / names[group_id]
    path.mkdir(exist_ok=True)
    if path.resolve().parent != directory.resolve():
        raise ValueError("分组结果目录指向输出目录之外，请检查目录链接。")
    return path


class TargetGroupsMixin:
    """服务主线程上的结构事务，失败回滚并回放原结构。"""

    def _commit_structure(self, targets=None, groups=None, allow_busy=False, root_order=None):
        if self._shutting_down or (self.is_busy and not allow_busy):
            self.snapshotChanged.emit(self.snapshot)
            return False
        if self._state_error and self._state_store is None:
            self.messageGenerated.emit(self._state_error, "error")
            return False
        previous = self.snapshot
        groups = tuple(groups if groups is not None else previous.groups)
        targets = tuple(targets if targets is not None else previous.targets)
        if ({t.target_id for t in previous.targets} - {t.target_id for t in targets}
                and (self.wordlist_tools.has_running_task or self.handshake_conversion.has_running_task)):
            self.messageGenerated.emit("文件任务仍在运行，请结束后再删除目标。", "warning")
            return False
        if len({g.group_id for g in groups}) != len(groups) or any(not g.group_id for g in groups):
            raise ValueError("分组身份为空或重复。")
        roots = target_root_order(targets, groups, previous.root_order if root_order is None else root_order)
        groups_by_id = {g.group_id: g for g in groups}
        groups = tuple(groups_by_id[identity] for identity in roots if identity in groups_by_id)
        ordered = ordered_targets(targets, groups, roots)
        if len(ordered) != len(targets):
            raise ValueError("目标引用了不存在的分组。")
        if len({g.group_id for g in groups}) != len(groups) or len({t.target_id for t in targets}) != len(targets):
            raise ValueError("目标或分组身份重复。")
        if {g.group_id for g in groups} & {t.target_id for t in targets}:
            raise ValueError("目标和分组不能共用身份。")
        active = previous.targets[previous.current_index].target_id if 0 <= previous.current_index < len(previous.targets) else ""
        self.snapshot = replace(previous, groups=groups, targets=ordered, root_order=roots,
                                current_index=next((i for i, t in enumerate(ordered) if t.target_id == active), -1))
        if not self._persist_targets(recover=True):
            self.snapshot = replace(previous, last_error=self._state_error,
                                    task_state=self.snapshot.task_state)
            self.snapshotChanged.emit(self.snapshot)
            return False
        retained = {t.target_id for t in ordered}
        self._final_passwords = {identity: password for identity, password in self._final_passwords.items()
                                 if identity in retained}
        self._encoded_passwords.intersection_update(retained)
        removed = tuple(t for t in previous.targets if t.target_id not in retained)
        if removed:
            from .cache_cleanup import cleanup_removed_targets
            # 发布信号前先占维护槽，避免回调启动新任务或重用刚删除的输入。
            root = self.work_dir()
            self._cleanup_protected = tuple(dict.fromkeys((*self._cleanup_protected,
                *(value for t in previous.targets for value in (t.source, t.result_file) if value))))
            protected = self._cleanup_protected
            try:
                self.cache_maintenance.enqueue(lambda cancel: cleanup_removed_targets(
                    root, removed, ordered, cancel, self.cache_maintenance.warning.emit, protected))
            except (OSError, RuntimeError) as exc:
                self.messageGenerated.emit(f"信号已从列表移除，但后台清理未能启动：{exc}。工作文件暂时保留。", "warning")
        self.snapshotChanged.emit(self.snapshot)
        self.targetsChanged.emit()
        return True

    def add_group(self, name="新建分组"):
        group = TargetGroup(uuid4().hex, unique_group_name(name, self.snapshot.groups))
        return group.group_id if self._commit_structure(groups=(*self.snapshot.groups, group)) else ""

    def create_group_from_selection(self, identities, name):
        """按稳定目标身份建组并移入；一次保存，失败保留原结构和勾选。"""
        wanted = set(identities)
        if not wanted or not wanted.issubset(t.target_id for t in self.snapshot.targets):
            return ""
        group = TargetGroup(uuid4().hex, unique_group_name(name, self.snapshot.groups))
        targets = tuple(replace(t, group_id=group.group_id) if t.target_id in wanted else t
                        for t in self.snapshot.targets)
        return group.group_id if self._commit_structure(targets, (*self.snapshot.groups, group)) else ""

    def rename_group(self, group_id, name):
        name = unique_group_name(name, self.snapshot.groups, group_id)
        return self._commit_structure(groups=tuple(replace(g, name=name) if g.group_id == group_id else g
                                                   for g in self.snapshot.groups))

    def delete_group(self, group_id):
        return self.delete_groups((group_id,))

    def delete_groups(self, group_ids, target_ids=()):
        """批量删除选中组及额外选中行，一次保存、一次后台清理任务。"""
        wanted = set(group_ids).intersection(g.group_id for g in self.snapshot.groups)
        selected = set(target_ids)
        if not wanted and not any(t.target_id in selected for t in self.snapshot.targets):
            return False
        targets = tuple(t for t in self.snapshot.targets if t.group_id not in wanted and t.target_id not in selected)
        groups = tuple(g for g in self.snapshot.groups if g.group_id not in wanted)
        return self._commit_structure(targets, groups, allow_busy=self.target_cleanup_only)

    def start_group_async(self, group_id, settings):
        """显式运行组内所有可执行目标，不修改任何勾选状态。"""
        if group_id not in {g.group_id for g in self.snapshot.groups}:
            return False
        return self.start_async(settings, target_ids=tuple(
            t.target_id for t in self.snapshot.targets if t.group_id == group_id))

    def export_group_passwords_async(self, group_id, settings):
        """按右击分组冻结已保存密码，复用辅助任务槽重新导出文档。"""
        if self.is_busy or self._shutting_down or group_id not in {g.group_id for g in self.snapshot.groups}:
            return False
        from .password_export import PasswordExportJob
        rows = tuple((t, self.password_for_display(t), t.target_id in self._encoded_passwords)
                     for t in self.snapshot.targets if t.group_id == group_id
                     and (t.status == "cracked" or self._final_passwords.get(t.target_id)))
        if not rows:
            self.messageGenerated.emit("这个文件夹里还没有已跑出的密码。", "info")
            self.taskFinishedNotice.emit("密码文档导出", "这个文件夹里还没有已跑出的密码。")
            return False
        return PasswordExportJob("password_export", (rows, settings.get("output_dir", ""),
                                 self.snapshot.groups)).start_for(self)

    def sort_targets(self, column, descending=False, passwords=None):
        """只排序各组内部；密码来自显示内存，缺失值始终排末尾。"""
        if column not in (1, 4):
            return False
        passwords = passwords or {}
        ordered = []
        for group_id in ("", *(g.group_id for g in self.snapshot.groups)):
            members = [t for t in self.snapshot.targets if t.group_id == group_id]
            if column == 1:
                members.sort(key=lambda t: t.status, reverse=descending)
            else:
                known = [t for t in members if passwords.get(t.hash_file)]
                missing = [t for t in members if t not in known]
                known.sort(key=lambda t: passwords[t.hash_file], reverse=descending)
                members = known + missing
            ordered.extend(members)
        ungrouped = iter(t.target_id for t in ordered if not t.group_id)
        group_ids = {g.group_id for g in self.snapshot.groups}
        roots = target_root_order(self.snapshot.targets, self.snapshot.groups, self.snapshot.root_order)
        roots = tuple(identity if identity in group_ids else next(ungrouped) for identity in roots)
        return self._commit_structure(targets=ordered, root_order=roots)

    def set_group_expanded(self, group_id, expanded):
        """仅保存展开偏好；空 ID 表示全部组，不重排目标或触发整页重复保存。"""
        if self._shutting_down or self._state_error:
            self.snapshotChanged.emit(self.snapshot)
            return False
        previous = self.snapshot
        groups = tuple(replace(g, expanded=bool(expanded))
                       if not group_id or g.group_id == group_id else g for g in previous.groups)
        if groups == previous.groups:
            return True
        self.snapshot = replace(previous, groups=groups)
        if not self._persist_targets(groups_only=True):
            self.snapshot = replace(self.snapshot, groups=previous.groups)
            self.snapshotChanged.emit(self.snapshot)
            return False
        self.snapshotChanged.emit(self.snapshot)
        return True

    def set_group_selected(self, group_id, selected):
        return self._commit_structure(targets=tuple(replace(t, selected=bool(selected) and t.status != "cracked") if t.group_id == group_id else t
                                                    for t in self.snapshot.targets))

    def select_password_status(self, cracked):
        """全表按终态选择子集，其他目标取消勾选，只保存一次。"""
        return self._commit_structure(targets=tuple(
            replace(t, selected=(t.status == "cracked") == bool(cracked)) for t in self.snapshot.targets))

    def move_targets(self, identities, group_id, before_id=""):
        if group_id and group_id not in {g.group_id for g in self.snapshot.groups}:
            return False
        wanted = set(identities)
        moving = [replace(t, group_id=group_id) for t in self.snapshot.targets if t.target_id in wanted]
        if not moving or before_id in wanted:
            return False
        kept = [t for t in self.snapshot.targets if t.target_id not in wanted]
        position = next((i for i, t in enumerate(kept) if t.target_id == before_id and t.group_id == group_id), len(kept))
        roots = [identity for identity in target_root_order(self.snapshot.targets, self.snapshot.groups,
                                                          self.snapshot.root_order) if identity not in wanted]
        if not group_id:
            position_root = roots.index(before_id) if before_id in roots else len(roots)
            roots[position_root:position_root] = [t.target_id for t in moving]
        return self._commit_structure(targets=kept[:position] + moving + kept[position:], root_order=roots)

    def move_groups(self, identities, before_id=""):
        wanted = set(identities)
        if before_id in wanted:
            return False
        moving = [g for g in self.snapshot.groups if g.group_id in wanted]
        if not moving:
            return False
        roots = [identity for identity in target_root_order(self.snapshot.targets, self.snapshot.groups,
                                                          self.snapshot.root_order) if identity not in wanted]
        position = roots.index(before_id) if before_id in roots else len(roots)
        roots[position:position] = [g.group_id for g in moving]
        return self._commit_structure(root_order=roots)


class FolderIntakeJob(CrackBackgroundJob):
    """后台递归枚举和内容名称预识别；主线程只接收待确认清单。"""

    def _run(self):
        from .hash_import import is_capture_file, is_supported_file
        deadline = time.monotonic() + 300
        entries, folders, notes, suggestions, diagnostics = [], [], [], {}, {}
        visited = 0

        def check():
            if self.cancel.is_set():
                raise InterruptedError("导入准备已取消。")
            if time.monotonic() > deadline:
                raise TimeoutError("目录导入准备超过五分钟，请缩小选择范围。")

        def add(path, group):
            check()
            try:
                metadata = path.lstat()
                if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400:
                    notes.append(f"{path}：链接或重解析点，已跳过。")
                    return
                if not stat.S_ISREG(metadata.st_mode) or not is_supported_file(path):
                    notes.append(f"{path}：不是支持的普通文件，已跳过。")
                    return
                if len(entries) >= 20000:
                    raise ValueError("导入文件超过 20000，请缩小选择范围。")
                if metadata.st_size > 64 * 1024 * 1024:
                    notes.append(f"{path}：超过 64 MiB，请拆分后导入。")
                    return
                entries.append((str(path), group))
                if is_capture_file(path):
                    from .hash_import import prepare_cap_ssids
                    names, reasons = prepare_cap_ssids((str(path),), self.cancel)
                    suggestions.update(names)
                    diagnostics.update(reasons)
            except OSError as exc:
                notes.append(f"{path}：{exc}；请检查文件及权限。")

        try:
            for raw in self.arguments[0]:
                check()
                path = Path(raw)
                try:
                    metadata = path.lstat()
                except OSError as exc:
                    notes.append(f"{path}：{exc}；请检查路径及权限。")
                    continue
                if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400:
                    notes.append(f"{path}：链接或重解析点，已跳过。")
                    continue
                if path.is_dir():
                    group = uuid4().hex
                    folders.append(TargetGroup(group, path.name or str(path)))
                    def onerror(error):
                        notes.append(f"目录读取失败：{error}")
                    for root, directories, files in os.walk(path, followlinks=False, onerror=onerror):
                        check()
                        visited += len(directories) + len(files)
                        if visited > 20000:
                            raise ValueError("目录条目超过 20000，请缩小导入范围。")
                        safe = []
                        for name in sorted(directories):
                            directory = Path(root, name)
                            try:
                                info = directory.lstat()
                                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                                    notes.append(f"{directory}：链接或重解析点，已跳过。")
                                else:
                                    safe.append(name)
                            except OSError as exc:
                                notes.append(f"{directory}：{exc}；请检查目录权限。")
                        directories[:] = safe
                        for name in sorted(files):
                            add(Path(root, name), group)
                elif path.is_file():
                    add(path, self.arguments[1])
                else:
                    notes.append(f"路径不存在，已跳过：{path}")
            self.result = (tuple(entries), tuple(folders), suggestions, tuple(notes), diagnostics)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self.completed.emit(self)
