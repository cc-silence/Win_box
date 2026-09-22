"""代理配置管理器。

主要作用：管理两级代理（一级代理 / 二级代理）的 HTTP 和 SOCKS 地址参数。
数据持久化到 config/proxy_config.json。

调用方式：
- ProxyConfigManager() 默认读写 config/proxy_config.json。
- 通过 get_http_url(level) / get_socks_url(level) 获取某级代理的完整 URL。
- 通过 has_any_proxy() 判断是否有任意一级代理地址已配置。
- 设置窗口通过 set_level(level, data) 更新参数，最后 save() 写盘。

注意：
- level 参数只接受 "primary"（一级）或 "secondary"（二级）。
- 判断某级代理是否可用：检查 http_host + http_port 是否均非空。
- 两级代理始终启用，没有独立的启用/禁用开关。
"""

from __future__ import annotations

import json
from pathlib import Path

from ..config_manager import CONFIG_DIR
from .config_store import ConfigPair, user_config_dir


PROXY_CONFIG_FILE = CONFIG_DIR / "proxy_config.json"

LEVEL_PRIMARY = "primary"
LEVEL_SECONDARY = "secondary"
VALID_LEVELS = (LEVEL_PRIMARY, LEVEL_SECONDARY)

DEFAULT_LEVEL_DATA = {
    "http_host": "",
    "http_port": "",
    "socks_host": "",
    "socks_port": "",
}


class ProxyConfigManager:
    """代理配置管理器。

    参数：path 可指定 JSON 文件路径，默认使用 config/proxy_config.json。
    副作用：首次读取时若文件不存在则创建空配置；save() 会写入磁盘。
    """

    def __init__(self, path: str | Path | None = None):
        # 默认构造（path=None）使用双份存储：主副本在用户级配置目录，镜像仍是
        # 软件目录 config/proxy_config.json；显式传入路径（测试等）退化为单文件。
        if path is None:
            self.path = PROXY_CONFIG_FILE
            self._pair = ConfigPair(user_config_dir() / "proxy_config.json", PROXY_CONFIG_FILE)
            self._data: dict | None = None
            return
        self.path = Path(path)
        self._pair = None
        self._data: dict | None = None

    def _ensure_loaded(self):
        """懒加载配置，读取最新副本后逐级补默认值。

        时间戳相同的双份副本优先主副本；文件损坏或不存在时恢复默认空配置。
        """
        if self._data is not None:
            return
        if self._pair is not None:
            raw = self._pair.read_newest_json()
        else:
            raw = None
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError, UnicodeDecodeError):
                    raw = None
        if not isinstance(raw, dict):
            raw = {}
        # 逐级合并默认值：升级后旧文件缺少的新字段自动补上，已有字段保留。
        self._data = {
            LEVEL_PRIMARY: merge_json_defaults(raw.get(LEVEL_PRIMARY), DEFAULT_LEVEL_DATA),
            LEVEL_SECONDARY: merge_json_defaults(raw.get(LEVEL_SECONDARY), DEFAULT_LEVEL_DATA),
        }

    def save(self):
        """将当前配置写入磁盘。

        副作用：双份存储时主副本必须成功、镜像失败静默降级；单文件模式创建 config
        目录（如需），覆盖写入 JSON 文件。
        """
        if self._pair is not None:
            self._pair.write_json(self._data)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # ── 查询 ──────────────────────────────────────────────

    def get_level(self, level: str) -> dict:
        """获取指定级别的代理参数副本。

        参数：level 是 "primary" 或 "secondary"。
        返回值：包含 http/socks 字段的 dict。
        """
        self._ensure_loaded()
        return dict(self._data.get(level, DEFAULT_LEVEL_DATA))

    def is_level_active(self, level: str) -> bool:
        """判断指定级别的 HTTP 代理地址是否已配置。

        返回值：http_host 和 http_port 均非空时返回 True。
        """
        data = self.get_level(level)
        return bool(data.get("http_host", "").strip() and data.get("http_port", "").strip())

    def get_http_url(self, level: str = LEVEL_PRIMARY) -> str:
        """返回指定级别的 HTTP 代理 URL，未配置时返回空字符串。"""
        data = self.get_level(level)
        host = data.get("http_host", "").strip()
        port = data.get("http_port", "").strip()
        if not host or not port:
            return ""
        return f"http://{host}:{port}"

    def get_socks_url(self, level: str = LEVEL_PRIMARY) -> str:
        """返回指定级别的 SOCKS 代理 URL，未配置时返回空字符串。"""
        data = self.get_level(level)
        host = data.get("socks_host", "").strip()
        port = data.get("socks_port", "").strip()
        if not host or not port:
            return ""
        return f"socks5://{host}:{port}"

    def has_any_proxy(self) -> bool:
        """判断是否有任意一级代理的 HTTP 地址已配置。"""
        return self.is_level_active(LEVEL_PRIMARY) or self.is_level_active(LEVEL_SECONDARY)

    def to_dict(self) -> dict:
        """返回完整的配置字典，用于分享包序列化。"""
        self._ensure_loaded()
        return {
            LEVEL_PRIMARY: self.get_level(LEVEL_PRIMARY),
            LEVEL_SECONDARY: self.get_level(LEVEL_SECONDARY),
        }

    def from_dict(self, data: dict):
        """从字典替换内存中的配置。

        参数：data 必须包含 "primary" 和 "secondary" 键。
        副作用：替换内存数据，不写盘。
        """
        self._ensure_loaded()
        if not isinstance(data, dict):
            return
        for level in VALID_LEVELS:
            if level in data and isinstance(data[level], dict):
                self._data[level] = merge_json_defaults(data[level], DEFAULT_LEVEL_DATA)

    # ── 修改 ──────────────────────────────────────────────

    def set_level(self, level: str, data: dict):
        """覆写指定级别的代理参数。"""
        self._ensure_loaded()
        self._data[level] = dict(data)


def merge_json_defaults(user_data, default_data):
    """递归合并 JSON dict：同名 key 用用户值，新 key 用默认值。"""
    from .config_merge import merge_json_defaults as _merge
    return _merge(user_data, default_data)
