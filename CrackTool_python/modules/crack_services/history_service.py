"""仅记录新完成的信号；历史与当前队列互不删除，复用可靠状态存储。"""
from dataclasses import asdict, fields
from datetime import datetime, timezone
import hashlib
from types import SimpleNamespace
from PySide6.QtCore import QObject, Signal
from modules.config_manager import make_portable_path, resolve_portable_path
from .models import CrackTarget, TargetGroup
from .import_policy import network_identity
from .state_store import CrackStateStore, progress_from_record


class HistoryStore(CrackStateStore):
    @staticmethod
    def validate(data):
        CrackStateStore.validate(data)
        for record in data["targets"]:
            if record.get("status") not in {"cracked", "exhausted"}:
                raise ValueError("跑包记录包含未完成信号，文件已保留，请恢复有效备份。")
            for key in ("hash_file", "source", "ssid", "ssid_hex", "bssid", "found_dictionary", "result_file"):
                if not isinstance(record.get(key, ""), str):
                    raise ValueError("跑包记录字段类型无效：" + key)
            names = record.get("completed_preset_names", [])
            if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
                raise ValueError("跑包记录的预设名称无效。")


class HistoryData:
    """拥有独立 JSON、网络身份索引和只读表格快照；不启动计算任务。"""
    def __init__(self):
        self.store = None
        self.records = ()
        self.groups = ()
        self.root_order = ()
        self.error = ""
        self.identities = frozenset()
        self.sequence = 0

    def configure(self, manager):
        """首次启动为空；不从旧跑包名单回填完成项。"""
        if self.store is not None:
            return
        primary, mirror = manager.crack_state_paths()
        adapter = SimpleNamespace(
            crack_state_paths=lambda: (primary.with_name("crack_history.json"),
                                       mirror.with_name("crack_history.json")),
            load=lambda: {"crack": {}})
        self.store = HistoryStore(adapter)
        try:
            self._accept(self.store.load_state())
        except (OSError, ValueError) as exc:
            self.error = f"跑包记录读取失败：{exc}。记录未清空；请恢复有效备份后再导入。"

    @staticmethod
    def target(record):
        """还原仅用于显示和判重的数据，不要求原工作文件仍存在。"""
        data = {f.name: record[f.name] for f in fields(CrackTarget) if f.name in record}
        data["progress"] = progress_from_record(data.get("progress"))
        for key in ("hash_file", "source", "result_file"):
            if data.get(key):
                data[key] = str(resolve_portable_path(data[key]))
        data["completed_preset_ids"] = tuple(data.get("completed_preset_ids", ()))
        return CrackTarget(**data)

    def _accept(self, data):
        records = tuple(data["targets"])
        identities = frozenset(identity for record in records
                               if (identity := network_identity(SimpleNamespace(
                                   ssid=record.get("ssid", ""), ssid_hex=record.get("ssid_hex", ""),
                                   bssid=record.get("bssid", "")))) is not None)
        self.sequence = data.get("completion_sequence", 0)
        self.records = records
        self.groups = tuple(TargetGroup(**g) for g in data["groups"])
        self.root_order = tuple(data["root_order"])
        self.identities = identities
        self.error = ""
        self._changed()

    def _changed(self):
        pass

    def _commit(self, records, groups, sequence=None):
        if self.error:
            raise ValueError(self.error)
        if self.store is None:
            return
        used = {r["group_id"] for r in records if r["group_id"]}
        groups = tuple(g for g in groups if g.group_id in used)
        roots = tuple(g.group_id for g in groups) + tuple(r["target_id"] for r in records if not r["group_id"])
        sequence = self.sequence if sequence is None else max(self.sequence, sequence)
        warning = self.store.save(list(records), [asdict(g) for g in groups], list(roots),
                                  completion_sequence=sequence)
        self._accept({"targets": records, "groups": [asdict(g) for g in groups], "root_order": roots,
                      "completion_sequence": sequence})
        return warning

    def record_completed(self, target, group, password, encoded, preset_names, *, sequence=0):
        """只接收单信号最终完成事件；取消、失败或预设中间轮次绝不入库。"""
        if target.status not in {"cracked", "exhausted"} or self.store is None:
            return ""
        if sequence and sequence <= self.sequence:
            return ""
        identity = network_identity(target)
        key = hashlib.sha256((identity[0].hex() + ":" + identity[1]).encode()).hexdigest() if identity else target.target_id
        record = asdict(target)
        record["completed_preset_ids"] = list(target.completed_preset_ids)
        record.update(target_id="history-" + key, selected=False, final_password=password,
                      final_password_encoded=bool(encoded), completed_at=datetime.now(timezone.utc).isoformat(),
                      completed_preset_names=[preset_names.get(i, i) for i in target.completed_preset_ids])
        for name in ("hash_file", "source", "result_file"):
            if record[name]:
                record[name] = make_portable_path(record[name])
        groups = list(self.groups)
        record["group_id"] = ""
        if group is not None:
            gid = "history-group-" + hashlib.sha256((group.group_id + "\0" + group.name).encode()).hexdigest()
            record["group_id"] = gid
            if not any(g.group_id == gid for g in groups):
                groups.append(TargetGroup(gid, group.name))
        records = list(self.records)
        index = next((i for i,r in enumerate(records) if r["target_id"] == record["target_id"]), None)
        if index is None:
            records.append(record)
        elif records[index].get("status") == "cracked" and target.status != "cracked":
            if sequence:
                return self._commit(records, self.groups, sequence) or ""
            return ""
        else:
            records[index] = record
        return self._commit(records, groups, sequence) or ""

    def delete(self, identities=(), group_ids=(), *, clear=False):
        """删除记录引用，不删除原包、结果文件或当前跑包列表。"""
        ids, groups = set(identities), set(group_ids)
        records = [] if clear else [r for r in self.records if r["target_id"] not in ids and r["group_id"] not in groups]
        return self._commit(records, self.groups) or ""


class CrackHistoryService(QObject, HistoryData):
    """GUI projection; background writers use HistoryData without QObjects."""
    changed = Signal()

    def __init__(self, parent=None):
        QObject.__init__(self, parent)
        HistoryData.__init__(self)
        self.accepted_revision = 0

    def _changed(self):
        self.changed.emit()

    def accept_committed(self, data, revision):
        if revision >= self.accepted_revision:
            self.accepted_revision = revision
            self._accept(data)

    def delete(self, identities=(), group_ids=(), *, clear=False):
        if self.store is None:
            return ""
        # Serialize deletion with completion delivery and merge against disk,
        # not a GUI projection whose queued update may still be in transit.
        with self.store._snapshots._guard.lock:
            latest = HistoryData()
            latest.store = self.store
            latest._accept(self.store.load_state())
            warning = latest.delete(identities, group_ids, clear=clear)
            self.accept_committed({"targets": latest.records,
                "groups": [asdict(group) for group in latest.groups],
                "root_order": latest.root_order, "completion_sequence": latest.sequence},
                self.store._snapshots.revision)
            return warning
