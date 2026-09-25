"""Durable completion outbox; task state and delivery intent share one commit."""
from dataclasses import asdict
from .models import TargetGroup


class HistoryDeliveryMixin:
    def _stage_history_completion(self, target):
        if self._state_store is None or target.status not in {"cracked", "exhausted"}:
            return
        group = next((g for g in self.snapshot.groups if g.group_id == target.group_id), None)
        record = asdict(target)
        record["completed_preset_ids"] = list(target.completed_preset_ids)
        record["final_password"] = self._final_passwords.get(target.target_id, "")
        record["final_password_encoded"] = target.target_id in self._encoded_passwords
        from modules.config_manager import make_portable_path
        for name in ("hash_file", "source", "result_file"):
            if record[name]:
                record[name] = make_portable_path(record[name])
        self._completion_sequence = max(self._completion_sequence, self.history.sequence) + 1
        presets = {p["id"]: p["name"] for p in self._current_preferences().get("dictionary_presets", ()) or ()}
        self._completion_outbox.append({"sequence": self._completion_sequence, "target": record,
                                       "group": asdict(group) if group else None, "presets": presets})

    def _flush_history_completions(self):
        if self._flushing_history or not self._completion_outbox:
            return
        self._flushing_history = True
        try:
            pending = list(self._completion_outbox)
            for entry in pending:
                record, group = entry["target"], entry["group"]
                warning = self.history.record_completed(
                    self.history.target(record),
                    TargetGroup(group["group_id"], group["name"], group.get("expanded", True)) if group else None,
                    record["final_password"], record["final_password_encoded"], entry["presets"],
                    sequence=entry["sequence"])
                if warning:
                    self.messageGenerated.emit(warning, "warning")
            # History is durable before acknowledgement. Its watermark survives deletion.
            self._completion_outbox = self._completion_outbox[len(pending):]
            if not self._persist_targets():
                self._completion_outbox = pending + self._completion_outbox
        except (OSError, ValueError) as exc:
            self._write_failures += 1
            message = f"跑包记录暂未写入：{exc}。完成结果和待补录信息已保存，重启后自动补录；请检查磁盘和文件权限。"
            if message != self._history_delivery_error:
                self.messageGenerated.emit(message, "error")
            self._history_delivery_error = message
        else:
            self._history_delivery_error = ""
        finally:
            self._flushing_history = False
