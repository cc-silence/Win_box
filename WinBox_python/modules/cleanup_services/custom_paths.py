"""自定义清理路径：配置持久化、目录校验与已确认范围的快照。"""
import os
from pathlib import Path
import stat

from modules.config_manager import BASE_DIR, resolve_portable_path
from modules.config_services.config_store import ConfigPair, user_config_dir
from modules.platform_services.cleanup_file_ops import within

MAX_PATHS = 64
CONFIG_NAME = "cleanup_paths.json"


def hard_protected_paths():
    """返回自定义清理也不能进入的系统、WinBox 和凭据目录；不访问文件内容。"""
    home = Path.home()
    values = [BASE_DIR, user_config_dir(), home / ".ssh", home / ".aws",
              home / ".gnupg", home / ".codex",
              Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) / "WinBox"]
    values.extend(Path(os.environ[name]) for name in
                  ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")
                  if os.environ.get(name))
    return tuple(values)


def validate_directory(value, *, require_exists=False, containers=()):
    """校验用户选择的本地子目录；拒绝盘根、系统目录、联接和通配路径，返回绝对 Path。"""
    text = str(value or "").strip()
    if not text or len(text) > 2048 or any(char in text for char in ("*", "?", "\n", "\r", "\x00")):
        raise ValueError("请填写明确的文件夹路径，不支持通配符或空路径。")
    path = resolve_portable_path(text)
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise ValueError("仅支持本机绝对目录，不支持网络共享或相对路径。")
    path = Path(os.path.abspath(path))
    if path == Path(path.anchor) or ":" in str(path)[2:]:
        raise ValueError("不能将磁盘根目录或设备路径作为清理目标。")
    home = Path.home()
    roots = [home, home.parent, Path(os.environ.get("PUBLIC", home.parent / "Public")),
             home / "AppData", Path(os.environ.get("APPDATA", home / "AppData/Roaming")),
             Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")), Path("C:/software")]
    roots.extend(home / name for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"))
    roots.extend(map(Path, containers))
    if any(os.path.normcase(str(path)) == os.path.normcase(os.path.abspath(root)) for root in roots):
        raise ValueError(f"范围过大：{path}。请选择需要清理的具体缓存子目录。")
    for root in hard_protected_paths():
        if within(path, root) or within(root, path):
            raise ValueError(f"该路径涉及系统、程序或凭据保护目录：{path}。")
    for component in (path, *path.parents):
        try:
            info = os.lstat(component)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"路径包含链接或目录联接，不能清理：{component}。")
    if path.exists() and not path.is_dir():
        raise ValueError(f"清理目标必须是文件夹：{path}。")
    if require_exists and not path.is_dir():
        raise ValueError(f"文件夹不存在：{path}。请重新选择。")
    return path


class CustomCleanupPaths:
    """复用双份原子配置保存勾选状态；只保存路径，不扫描或删除目标内容。"""
    def __init__(self, pair=None):
        self.pair = pair or ConfigPair(user_config_dir() / CONFIG_NAME, BASE_DIR / "config" / CONFIG_NAME)

    def normalize(self, entries, *, require_exists=False, containers=()):
        """标准化最多 64 个目录并拒绝重复或重叠路径，返回可移植配置列表。"""
        if not isinstance(entries, list) or len(entries) > MAX_PATHS:
            raise ValueError("自定义清理路径必须是列表，最多添加 64 个文件夹。")
        result, paths = [], []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("enabled", True), bool):
                raise ValueError("自定义清理配置格式无效，请重新设置。")
            enabled = entry.get("enabled", True)
            path = validate_directory(entry.get("path"), require_exists=require_exists and enabled,
                                      containers=containers)
            if any(within(path, other) or within(other, path) for other in paths):
                raise ValueError(f"清理路径重复或互相包含：{path}。请只保留其中一个目录。")
            paths.append(path)
            try:
                portable = str(Path("{USER_HOME}") / path.relative_to(Path.home()))
            except ValueError:
                portable = str(path)
            result.append({"path": portable, "enabled": enabled})
        return result

    def load(self):
        """读取小体积配置，不读取目录内容；损坏或过大时明确报错而不扩大清理范围。"""
        existing = False
        for path in (self.pair.primary, self.pair.mirror):
            if path.is_file():
                existing = True
                if path.stat().st_size > 256 * 1024:
                    raise ValueError("自定义清理配置超过大小限制，请检查 cleanup_paths.json。")
        data = self.pair.read_newest_json()
        if data is None:
            if existing:
                raise ValueError("自定义清理配置损坏，请重新设置。")
            return []
        return self.normalize(data.get("paths", []))

    def save(self, entries, *, containers=()):
        """保存前重新校验已启用目录；主副本成功后返回规范化列表。"""
        value = self.normalize(entries, require_exists=True, containers=containers)
        self.pair.write_json({"paths": value})
        return value

    def active_paths(self, entries=None, *, containers=()):
        """执行前核对已勾选目录并返回路径快照，不自动添加截图或默认目录。"""
        value = self.normalize(self.load() if entries is None else entries, containers=containers)
        return tuple(validate_directory(item["path"], containers=containers)
                     for item in value if item["enabled"])
