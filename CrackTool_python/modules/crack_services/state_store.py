"""服务拥有的目标状态存储；旧配置仅在首次创建状态文件时迁移。"""

import os
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .models import CrackProgress
from .atomic_json import AtomicJsonSnapshots
from .state_archive import StateArchive, encode, digest


def legacy_final_password(result_file):
    """有界读取已发布的旧 TXT，保留密码空格和制表符；缺失时不推测。"""
    from pathlib import Path

    if not result_file:
        return ""
    try:
        with Path(result_file).open(encoding="utf-8") as stream:
            text = stream.read(65537)
    except (OSError, UnicodeError):
        return ""
    if len(text) > 65536:
        return ""
    lines = text.rstrip("\r\n").split("\n")
    if len(lines) == 3 and lines[0].startswith("信号名称：") and lines[1].startswith("文件名称：") and lines[2].startswith("密码："):
        password = lines[2][len("密码："):]
        if password.startswith("$HEX[") and password.endswith("]"):
            try:
                return bytes.fromhex(password[5:-1]).decode("utf-8")
            except (ValueError, UnicodeError):
                return ""
        return password
    fields = lines[-1].split("\t", 2)
    return fields[2] if len(fields) == 3 else ""


def progress_from_record(value):
    """只恢复声明的进度字段，拒绝错误类型和非有限数字。"""
    import math

    source = value if isinstance(value, dict) else {}
    defaults = asdict(CrackProgress())
    for key, default in defaults.items():
        value = source.get(key, default)
        if isinstance(default, bool):
            defaults[key] = CaptureSettingsManager._bool(value, default)
        elif isinstance(default, (int, float)):
            try:
                number = type(default)(value)
                defaults[key] = max(0, number) if math.isfinite(number) else default
            except (TypeError, ValueError, OverflowError):
                pass
        else:
            defaults[key] = str(value or "")[:2048]
    defaults["guess"] = ""
    return CrackProgress(**defaults)


class CrackStateStore:
    """在普通配置旁原子保存名单、最终密码和终局进度。"""

    def __init__(self, settings_manager):
        self.manager = settings_manager
        paths = (settings_manager.crack_state_paths()
                 if hasattr(settings_manager, "crack_state_paths") else None)
        if paths is None:
            self.path = settings_manager.path.with_suffix(".crack-state.json")
            self._mirror_path = None
        else:
            self.path, self._mirror_path = (Path(item) for item in paths)
        self._snapshots = AtomicJsonSnapshots(self.path, self._normalize, retain_previous=True)
        self._mirror = (AtomicJsonSnapshots(self._mirror_path, self._normalize, retain_previous=True)
                        if self._mirror_path is not None and self._mirror_path != self.path else None)
        self._archives = [StateArchive(self.path, self._normalize)]
        if self._mirror is not None:
            self._archives.append(StateArchive(self._mirror_path, self._normalize))
        self._warning = ""
        self._damaged_paths = set()
        self.recovery_path = self._snapshots.recovery_path

    @property
    def warning(self):
        """回放最近一次读取或保存的降级提示。"""
        return self._warning

    def load(self):
        """状态文件存在时以其为准，空名单也是有效状态；损坏不覆盖。"""
        return self.load_state()["targets"]

    def load_state(self):
        """主、备用、上一版及镜像统一校验；选最新有效版本，绝不把损坏当空列表。"""
        with self._snapshots._guard.lock:
            return self._load_state()

    def _load_state(self):
        candidates, errors = [], []
        for snapshots in (self._snapshots, self._mirror):
            if snapshots is None:
                continue
            try:
                data = snapshots.load()
                if data is not None:
                    candidates.append((snapshots.loaded_revision, snapshots, data))
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
            self._damaged_paths.update(snapshots.invalid_paths)
        legacy_candidates = tuple(candidates)
        for archive in self._archives:
            try:
                data = archive.load()
                if data is not None:
                    candidates.append((archive.loaded_revision, archive, data))
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
        if candidates:
            revision, source, data = max(candidates,
                key=lambda item: (item[0], not bool(item[1].warning), isinstance(item[1], StateArchive)))
            self._snapshots.revision = max(self._snapshots.revision, revision)
            self._warning = source.warning
            if isinstance(source, StateArchive) and not any(
                    number == revision and saved == data for number, _, saved in legacy_candidates):
                self._warning = "已从独立校验备份恢复信号名单和可用进度。" + self._warning
            if source is self._mirror:
                self._warning = f"已从软件目录镜像恢复目标状态：{source.path}。" + self._warning
            if self._damaged_paths and not self._warning:
                self._warning = "部分状态副本损坏，已使用有效备份；损坏原件保留。"
            if errors:
                self._warning += "其他状态副本损坏，已使用有效快照：" + "；".join(errors)
            return data
        if errors:
            raise ValueError("没有可恢复的完整目标状态；损坏文件保留，未清空名单。" + "；".join(errors))
        return self._normalize(
            {"version": 1, "targets": self.manager.load()["crack"].get("targets", [])})

    def _preserve_damaged(self):
        """恢复后首次写入前保留损坏现场；备份失败则停止覆盖。"""
        for path in tuple(self._damaged_paths):
            if path.exists():
                backup = path.with_name(path.name + ".corrupt-" + uuid4().hex + ".bak")
                raw = path.read_bytes()
                with backup.open("xb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
            self._damaged_paths.remove(path)

    def _normalize(self, data):
        """沿用旧版迁移与引用校验，不修改磁盘内容。"""
        if isinstance(data, dict) and "_integrity_sha256" in data:
            checksum = data["_integrity_sha256"]
            unsigned = {key: value for key, value in data.items()
                        if key not in {"_integrity_sha256", "revision"}}
            if not isinstance(checksum, str) or digest(encode(unsigned)) != checksum:
                raise ValueError(f"状态内容完整性校验失败：{self.path}。")
            data = unsigned
        if not isinstance(data, dict) or data.get("version") not in (1, 2) or not isinstance(data.get("targets"), list):
            raise ValueError(f"目标状态文件无效：{self.path}，请检查或恢复备份。")
        if data["version"] == 1:
            if any(not isinstance(t, dict) for t in data["targets"]):
                raise ValueError("旧目标状态包含无效记录，请恢复备份。")
            data = dict(data, version=2, groups=[],
                        targets=[dict(t, target_id=t.get("target_id") or uuid4().hex, group_id="") for t in data["targets"]])
        self.validate(data)
        if data.get("grouping_version", 1) == 1 and any(g["group_id"] == "default" for g in data["groups"]):
            roots = data.get("root_order", [t["target_id"] for t in data["targets"] if not t["group_id"]]
                             + [g["group_id"] for g in data["groups"]])
            data = dict(data, root_order=[identity for root in roots for identity in
                ([t["target_id"] for t in data["targets"] if t["group_id"] == "default"] if root == "default" else [root])])
            data = dict(data, groups=[g for g in data["groups"] if g["group_id"] != "default"],
                        targets=[dict(t, group_id="") if t["group_id"] == "default" else t for t in data["targets"]])
        if "root_order" not in data:
            data = dict(data, root_order=[t["target_id"] for t in data["targets"] if not t["group_id"]]
                        + [g["group_id"] for g in data["groups"]])
        data = dict(data, grouping_version=2)
        self.validate(data)
        return data

    @staticmethod
    def validate(data):
        """拒绝重复身份、悬空引用与损坏结构，保留现场供恢复。"""
        if type(data.get("revision", 0)) is not int or data.get("revision", 0) < 0:
            raise ValueError("目标状态版本序号无效，请检查或恢复备份。")
        if type(data.get("grouping_version", 1)) is not int or data.get("grouping_version", 1) not in (1, 2):
            raise ValueError("目标分组格式版本无效，请检查版本或恢复备份。")
        sequence = data.get("completion_sequence", 0)
        outbox = data.get("completion_outbox", [])
        if type(sequence) is not int or sequence < 0 or not isinstance(outbox, list):
            raise ValueError("Invalid completion journal metadata")
        last_sequence = 0
        for entry in outbox:
            if not isinstance(entry, dict):
                raise ValueError("Invalid completion journal entry")
            number = entry.get("sequence")
            target, group, presets = entry.get("target"), entry.get("group"), entry.get("presets")
            if (type(number) is not int or not last_sequence < number <= sequence
                    or not isinstance(target, dict) or target.get("status") not in {"cracked", "exhausted"}
                    or not isinstance(target.get("final_password"), str)
                    or type(target.get("final_password_encoded")) is not bool
                    or not isinstance(presets, dict)
                    or any(not isinstance(k, str) or not isinstance(v, str) for k, v in presets.items())):
                raise ValueError("Invalid completion journal payload")
            CrackStateStore.validate({"targets": [target], "groups": [group] if group is not None else []})
            last_sequence = number
        groups = data.get("groups")
        targets = data.get("targets")
        if not isinstance(groups, list) or not isinstance(targets, list):
            raise ValueError("目标状态缺少分组或目标列表。")
        ids = set()
        for group in groups:
            if (not isinstance(group, dict) or not isinstance(group.get("group_id"), str)
                    or not group["group_id"] or group["group_id"] in ids
                    or not isinstance(group.get("name"), str) or not group["name"].strip()
                    or not isinstance(group.get("expanded", True), bool)):
                raise ValueError("目标分组状态损坏，请恢复备份。")
            ids.add(group["group_id"])
        seen = set()
        for target in targets:
            if (not isinstance(target, dict) or not isinstance(target.get("target_id"), str)
                    or not target["target_id"] or target["target_id"] in seen or target["target_id"] in ids
                    or target.get("group_id") not in ids | {""} or not target.get("hash_file")):
                raise ValueError("目标身份或分组引用损坏，请恢复备份。")
            seen.add(target["target_id"])
            if "final_password" in target and not isinstance(target["final_password"], str):
                raise ValueError("目标最终密码记录损坏，请恢复备份。")
            history = target.get("completed_preset_ids", [])
            if (not isinstance(history, list) or any(not isinstance(identity, str) or not identity for identity in history)
                    or len(set(history)) != len(history)):
                raise ValueError("目标预设完成记录损坏，请恢复备份。")
        if "root_order" in data:
            roots = data["root_order"]
            expected = ids | {t["target_id"] for t in targets if not t["group_id"]}
            if (not isinstance(roots, list) or any(not isinstance(root, str) for root in roots)
                    or len(roots) != len(expected) or set(roots) != expected):
                raise ValueError("目标顶层顺序损坏，请恢复备份。")

    def save(self, targets, groups=None, root_order=None, *, completion_outbox=(), completion_sequence=0):
        """先同步临时文件再替换；失败保留上次成功状态。"""
        if groups is None:
            groups = []
            targets = [dict(t, target_id=t.get("target_id") or uuid4().hex,
                            group_id=t.get("group_id", "")) for t in targets]
        data = {"version": 2, "grouping_version": 2, "targets": targets, "groups": groups}
        data.update(completion_outbox=list(completion_outbox), completion_sequence=completion_sequence)
        data["root_order"] = list(root_order) if root_order is not None else (
            [t["target_id"] for t in targets if not t["group_id"]] + [g["group_id"] for g in groups])
        self.validate(data)
        with self._snapshots._guard.lock:
            return self._save_state(data)

    def _save_state(self, data):
        self._preserve_damaged()
        sealed = dict(data, _integrity_sha256=digest(encode(data)))
        warning = self._snapshots.save(sealed)
        if self._mirror is not None:
            try:
                # 镜像写入本次已提交数据，不重读可能陈旧的主文件。
                self._mirror.revision = max(self._mirror.revision, self._snapshots.revision)
                mirror_warning = self._mirror.save(sealed)
                if mirror_warning:
                    warning += mirror_warning
            except (OSError, ValueError) as exc:
                warning += f"目标主状态已保存，但软件目录镜像同步失败：{exc}。请检查目录权限和磁盘。"
        revision = max(self._snapshots.revision,
                       self._mirror.revision if self._mirror is not None else 0)
        self._snapshots.revision = revision
        for archive in self._archives:
            try:
                archive.save(data, revision)
                if archive.warning:
                    warning += "独立备份已保存，部分旧损坏文件保留待检查：" + archive.warning
            except (OSError, ValueError) as exc:
                warning += f"独立恢复备份未完整更新：{archive.root}；{exc}。请处理存储问题后再继续跑包。"
        self._warning = warning
        return warning
