"""常用命令列表的数据模型和配置管理器。"""

import uuid
from pathlib import Path

from modules.config_manager import BASE_DIR, make_portable_path, normalize_app_resource_path, resolve_portable_path
from modules.config_services.quick_settings_manager import ENTRY_TYPES, QuickSettingsManager


COMMAND_ITEMS_FILE = BASE_DIR / "config" / "command_items.json"
COMMAND_MODES = {"shell_open", "cmd", "powershell", "bat", "hta", "exe"}


class CommandItem:
    """一条用户可配置的常用命令或分隔符。

    参数：command_mode 指定系统入口、CMD、PowerShell 或文件启动方式；command_text 保存
    主命令文本或可移植目标文件路径；fallback_command_text 是主命令无法启动时才尝试的
    可选备用命令。
    返回值：CommandItem 实例。
    副作用：只保存内存数据；由 CommandItemsManager 负责写入 JSON。
    调用限制：分隔符不执行命令，命令条目必须有名称、执行方式和命令内容。
    """

    def __init__(
        self,
        name,
        command_mode,
        command_text,
        fallback_command_text="",
        icon_path="",
        notes="",
        arguments="",
        working_dir="",
        admin_required=False,
        item_id=None,
        sort_order=0,
        entry_type="action",
    ):
        if entry_type not in ENTRY_TYPES:
            raise ValueError(f"不支持的条目类型: {entry_type}")
        if entry_type == "action" and command_mode not in COMMAND_MODES:
            raise ValueError(f"不支持的命令执行方式: {command_mode}")
        if entry_type == "action" and (not str(name).strip() or not str(command_text).strip()):
            raise ValueError("名称和命令内容不能为空")
        if entry_type == "separator":
            command_mode = "separator"
            command_text = ""
            fallback_command_text = ""
            icon_path = ""
            notes = ""
            arguments = ""
            working_dir = ""
            admin_required = False

        self.id = item_id or str(uuid.uuid4())
        self.entry_type = entry_type
        self.name = str(name)
        self.command_mode = command_mode
        self.command_text = command_text
        self.fallback_command_text = fallback_command_text
        self.icon_path = icon_path
        self.notes = notes
        self.arguments = arguments
        self.working_dir = working_dir
        self.admin_required = bool(admin_required)
        self.sort_order = int(sort_order or 0)

    @property
    def is_separator(self):
        """返回当前条目是否只用于命令列表分组显示。"""
        return self.entry_type == "separator"

    def to_dict(self):
        """转换为可保存到 command_items.json 的字典。"""
        return {
            "id": self.id,
            "entry_type": self.entry_type,
            "name": self.name,
            "command_mode": self.command_mode,
            "command_text": self.command_text,
            "fallback_command_text": self.fallback_command_text,
            "icon_path": self.icon_path,
            "notes": self.notes,
            "arguments": self.arguments,
            "working_dir": self.working_dir,
            "admin_required": self.admin_required,
            "sort_order": self.sort_order,
        }

    @classmethod
    def from_dict(cls, data):
        """从 JSON 字典恢复命令条目，缺失字段使用安全默认值。"""
        mode = data.get("command_mode", "shell_open")
        entry_type = data.get("entry_type", "separator" if mode == "separator" else "action")
        return cls(
            name=data.get("name", ""),
            command_mode=mode,
            command_text=data.get("command_text", ""),
            fallback_command_text=data.get("fallback_command_text", ""),
            icon_path=data.get("icon_path", ""),
            notes=data.get("notes", ""),
            arguments=data.get("arguments", ""),
            working_dir=data.get("working_dir", ""),
            admin_required=data.get("admin_required", False),
            item_id=data.get("id"),
            sort_order=data.get("sort_order", 0),
            entry_type=entry_type,
        )

    def resolve_icon_path(self):
        """解析图标的可移植路径；不检查文件是否存在。"""
        return resolve_portable_path(self.icon_path)

    def resolve_working_dir(self):
        """解析工作目录的可移植路径；不检查目录是否存在。"""
        return resolve_portable_path(self.working_dir)

    def portable_icon_path(self):
        """把图标路径转换为可移植格式。"""
        return make_portable_path(self.icon_path)


class CommandItemsManager(QuickSettingsManager):
    """复用启动器集合 CRUD 的常用命令配置管理器。"""

    def __init__(self, path: Path = COMMAND_ITEMS_FILE):
        """创建命令配置管理器，默认读写 config/command_items.json。"""
        super().__init__(path=path, item_class=CommandItem)

    def _normalize_resource_paths(self, data):
        """标准化常用命令中受 WinBox 管理的资源路径。

        shell_open、cmd、powershell 的命令文本是用户机器命令，不能改写；只有
        图标、工作目录和 BAT/HTA/随包 EXE 文件目标可安全转为 {APP_DIR}。
        """

        changed = False
        for item in data.get("items", []):
            if not isinstance(item, dict) or item.get("entry_type", "action") == "separator":
                continue
            for field, roots in (
                ("icon_path", {"images"}),
                ("working_dir", {"images", "user_scripts", "bin", "themes", "config"}),
            ):
                original = item.get(field, "")
                normalized = normalize_app_resource_path(original, roots)
                if normalized != original:
                    item[field] = normalized
                    changed = True
            mode = item.get("command_mode", "")
            if mode in {"bat", "hta"}:
                roots = {"user_scripts"}
            elif mode == "exe":
                roots = {"bin", "images", "user_scripts", "themes", "config"}
            else:
                continue
            for field in ("command_text", "fallback_command_text"):
                original = item.get(field, "")
                normalized = normalize_app_resource_path(original, roots)
                if normalized != original:
                    item[field] = normalized
                    changed = True
        return changed
