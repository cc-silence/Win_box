"""归档副本的独立配置标识，防止与原安装互相覆盖设置。"""
import json
import sys
from pathlib import Path
from uuid import UUID

PROFILE_FILE = "portable-profile.json"


def profile_id(root=None):
    """读取安装目录的副本标识；只接受标准 UUID，不接受外部路径。"""
    if root is None:
        root = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2]
    path = Path(root) / 'config' / PROFILE_FILE
    if not path.exists():
        return None
    if path.stat().st_size > 2048:
        raise ValueError('Portable profile marker is too large')
    value = json.loads(path.read_text(encoding='utf-8'))
    identity = value.get('id')
    if value.get('schema') != 1 or not isinstance(identity, str) or str(UUID(identity)) != identity:
        raise ValueError('Invalid portable profile marker')
    return identity
