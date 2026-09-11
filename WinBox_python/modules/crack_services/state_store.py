"""服务拥有的目标状态存储；旧配置仅在首次创建状态文件时迁移。"""

import json
import os
from dataclasses import asdict
from uuid import uuid4

from modules.config_services.capture_settings_manager import CaptureSettingsManager
from .models import CrackProgress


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
    return CrackProgress(**defaults)


class CrackStateStore:
    """在配置旁原子保存名单和终局进度，不包含密码正文。"""

    def __init__(self, settings_manager):
        self.manager = settings_manager
        self.path = settings_manager.path.with_suffix(".crack-state.json")

    def load(self):
        """状态文件存在时以其为准，空名单也是有效状态；损坏不覆盖。"""
        if not self.path.exists():
            return self.manager.load()["crack"]["targets"]
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("targets"), list):
            raise ValueError(f"目标状态文件无效：{self.path}，请检查或恢复备份。")
        return data["targets"]

    def save(self, targets):
        """先同步临时文件再替换；失败保留上次成功状态。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + f".{uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump({"version": 1, "targets": targets}, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)
