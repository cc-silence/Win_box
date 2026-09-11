"""更新脚本与界面共用的诊断路径规则；不改变工作区和恢复文件。"""

import hashlib
import os
import tempfile
from pathlib import Path
from uuid import uuid4


def diagnostic_log_path(workspace, name):
    """按工作区身份返回 TEMP 中的诊断路径；无工作区时生成独立身份。"""
    if Path(name).name != name or not name or ":" in name:
        raise ValueError("诊断文件名无效。")
    identity = os.path.normcase(str(Path(workspace).resolve())) if workspace else uuid4().hex
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return Path(tempfile.gettempdir()) / "WinBox" / "diagnostics" / key / name
