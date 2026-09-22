"""服务拥有的目标状态存储；旧配置仅在首次创建状态文件时迁移。"""

import json
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .models import CrackProgress
from .atomic_json import AtomicJsonSnapshots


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
        self._snapshots = AtomicJsonSnapshots(self.path, self._normalize)
        self.recovery_path = self._snapshots.recovery_path

    @property
    def warning(self):
        """回放最近一次读取或保存的降级提示。"""
        return self._snapshots.warning

    def load(self):
        """状态文件存在时以其为准，空名单也是有效状态；损坏不覆盖。"""
        return self.load_state()["targets"]

    def load_state(self):
        """恢复最新有效快照；主副本缺失时回退镜像，之后才考虑旧配置。"""
        data = self._snapshots.load()
        if data is not None:
            return data
        data = self._load_mirror()
        if data is not None:
            return data
        return self._normalize(
            {"version": 1, "targets": self.manager.load()["crack"].get("targets", [])})

    def _load_mirror(self):
        """读镜像副本并校验；缺失或损坏返回 None，不抛错。"""
        if self._mirror_path is None:
            return None
        try:
            text = self._mirror_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None
        try:
            data = json.loads(text)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        try:
            return self._normalize(data)
        except ValueError:
            return None

    def _mirror_committed(self):
        """主快照落盘后尽力同步镜像；失败静默，读时回退。"""
        if self._mirror_path is None:
            return
        try:
            raw = self.path.read_bytes()
        except OSError:
            return
        try:
            self._mirror_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._mirror_path.with_name(self._mirror_path.name + ".tmp")
            temporary.write_bytes(raw)
            temporary.replace(self._mirror_path)
        except OSError:
            pass

    def _normalize(self, data):
        """沿用旧版迁移与引用校验，不修改磁盘内容。"""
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

    def save(self, targets, groups=None, root_order=None):
        """先同步临时文件再替换；失败保留上次成功状态。"""
        if groups is None:
            groups = []
            targets = [dict(t, target_id=t.get("target_id") or uuid4().hex,
                            group_id=t.get("group_id", "")) for t in targets]
        data = {"version": 2, "grouping_version": 2, "targets": targets, "groups": groups}
        data["root_order"] = list(root_order) if root_order is not None else (
            [t["target_id"] for t in targets if not t["group_id"]] + [g["group_id"] for g in groups])
        self.validate(data)
        warning = self._snapshots.save(data)
        self._mirror_committed()
        return warning
