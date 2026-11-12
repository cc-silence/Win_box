import json
import copy
import unicodedata
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from modules.config_manager import (
    APP_DIR_TOKEN,
    BASE_DIR,
    USER_DOWNLOADS_TOKEN,
    USER_HOME_TOKEN,
    make_portable_path,
    normalize_app_resource_path,
    resolve_portable_path,
)


# 快速设置配置文件路径
QUICK_SETTINGS_FILE = BASE_DIR / "config" / "quick_settings.json"

# 支持的目标类型
TARGET_TYPES = {"bat", "ps1", "hta", "exe"}
ENTRY_TYPES = {"action", "separator"}
ICON_SIZE_STEPS = (64, 96, 128, 160, 192)
DEFAULT_ICON_SIZE = ICON_SIZE_STEPS[0]


def icon_size_layout(size: int) -> Dict:
    """根据用户档位生成宽按钮尺寸和缩小后的图标尺寸。

    用户选择的档位仍作为整体密度档位保存；实际图标使用档位的一半，按钮横向留出
    更多空间给名称换行显示。这样长名称不会被迫压缩成很窄的竖向卡片。
    """
    normalized = min(ICON_SIZE_STEPS, key=lambda step: abs(step - int(size)))
    display_icon_size = max(32, normalized // 2)
    return {
        "icon_size": display_icon_size,
        "button_width": normalized + 72,
        "button_height": display_icon_size + 52,
        "spacing": 8,
    }

class QuickSettingsItem:
    """快速设置项目数据模型"""

    def __init__(
        self,
        name: str,
        target_type: str,
        target_path: str,
        icon_path: str = "",
        notes: str = "",
        arguments: str = "",
        working_dir: str = "",
        admin_required: bool = False,
        pass_caller_desktop: bool = False,
        item_id: str = None,
        sort_order: int = 0,
        entry_type: str = "action",
        confirmation_required: bool = False,
        confirmation_message: str = "",
    ):
        """创建快捷设置条目或分隔符。

        分隔符允许名称为空，也不需要目标文件；快捷设置仍然必须提供有效的目标类型和路径。
        """
        if entry_type not in ENTRY_TYPES:
            raise ValueError(f"不支持的条目类型: {entry_type}")
        if entry_type == "action" and target_type not in TARGET_TYPES:
            raise ValueError(f"不支持的目标类型: {target_type}，允许的类型: {TARGET_TYPES}")
        if entry_type == "action" and (not name or not target_path):
            raise ValueError("名称和目标路径不能为空")
        if entry_type == "separator":
            target_type = "separator"
            target_path = ""
            icon_path = ""
            arguments = ""
            working_dir = ""
            admin_required = False
            pass_caller_desktop = False
            confirmation_required = False
            confirmation_message = ""

        self.id = item_id or str(uuid.uuid4())
        self.entry_type = entry_type
        self.name = name
        self.target_type = target_type
        self.target_path = target_path
        self.icon_path = icon_path
        self.notes = notes
        self.arguments = arguments
        self.working_dir = working_dir
        self.admin_required = admin_required
        # 仅供需要保存到原始调用者桌面的提权脚本使用，编辑页不直接展示该内部参数。
        self.pass_caller_desktop = bool(pass_caller_desktop)
        self.sort_order = sort_order
        self.confirmation_required = bool(confirmation_required)
        self.confirmation_message = str(confirmation_message or "")

    def to_dict(self) -> Dict:
        """转换为字典，用于 JSON 序列化"""
        return {
            "id": self.id,
            "entry_type": self.entry_type,
            "name": self.name,
            "target_type": self.target_type,
            "target_path": self.target_path,
            "icon_path": self.icon_path,
            "notes": self.notes,
            "arguments": self.arguments,
            "working_dir": self.working_dir,
            "admin_required": self.admin_required,
            "pass_caller_desktop": self.pass_caller_desktop,
            "confirmation_required": self.confirmation_required,
            "confirmation_message": self.confirmation_message,
            "sort_order": self.sort_order,
        }

    @classmethod
    def from_dict(cls, data: Dict) -> "QuickSettingsItem":
        """从字典创建实例"""
        target_type = data.get("target_type", "exe")
        entry_type = data.get("entry_type", "separator" if target_type == "separator" else "action")
        return cls(
            item_id=data.get("id"),
            name=data.get("name", ""),
            target_type=target_type,
            target_path=data.get("target_path", ""),
            icon_path=data.get("icon_path", ""),
            notes=data.get("notes", ""),
            arguments=data.get("arguments", ""),
            working_dir=data.get("working_dir", ""),
            admin_required=data.get("admin_required", False),
            pass_caller_desktop=data.get("pass_caller_desktop", False),
            sort_order=data.get("sort_order", 0),
            entry_type=entry_type,
            confirmation_required=data.get("confirmation_required", False),
            confirmation_message=data.get("confirmation_message", ""),
        )

    @property
    def is_separator(self) -> bool:
        """返回当前条目是否为主界面分隔符。"""
        return self.entry_type == "separator"

    def portable_target_path(self) -> str:
        """返回可移植路径的目标路径"""
        return make_portable_path(self.target_path)

    def portable_icon_path(self) -> str:
        """返回可移植路径的图标路径"""
        return make_portable_path(self.icon_path)

    def portable_working_dir(self) -> str:
        """返回可移植路径的工作目录"""
        return make_portable_path(self.working_dir)

    def resolve_target_path(self) -> Path:
        """解析为真实路径的目标路径"""
        return resolve_portable_path(self.target_path)

    def resolve_icon_path(self) -> Path:
        """解析为真实路径的图标路径"""
        return resolve_portable_path(self.icon_path)

    def resolve_working_dir(self) -> Path:
        """解析为真实路径的工作目录"""
        return resolve_portable_path(self.working_dir)


class QuickSettingsManager:
    """管理启动器集合配置文件。

    参数：path 是对应业务的 JSON 文件路径；item_class 是条目数据模型。
    返回值：实例提供通用 CRUD、分隔符分组和图标尺寸配置方法。
    副作用：新增、编辑、删除和排序方法会写入配置文件。
    调用限制：条目模型必须提供 from_dict()、to_dict()、id 和 is_separator。
    """

    def __init__(self, path: Path = QUICK_SETTINGS_FILE, item_class=QuickSettingsItem):
        self.path = path
        self.item_class = item_class
        self._ensure_config_dir()
        self._dirty = False

    def is_dirty(self):
        """返回自上次 clear_dirty() 以来是否有编辑操作写入过磁盘。"""
        return self._dirty

    def clear_dirty(self):
        """重置 dirty 标记，由设置窗口确定后调用。"""
        self._dirty = False

    def _ensure_config_dir(self):
        """确保配置目录存在"""
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> Dict:
        """加载配置文件，不存在则返回默认配置"""
        if not self.path.exists():
            return self._default_config()
        try:
            with self.path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            # 基本验证
            if not isinstance(data, dict):
                return self._default_config()
            if "items" not in data:
                data["items"] = []
            if "grid_columns" not in data:
                data["grid_columns"] = 4
            if self._normalize_resource_paths(data):
                # 配置目录被直接替换时，随包图标、脚本和工作目录不会经过编辑页。
                # 在首次加载时迁移并回写，后续复制配置仍能保持可移植。
                self.save(data)
            return data
        except (json.JSONDecodeError, KeyError):
            return self._default_config()

    def save(self, data: Dict):
        """保存配置到文件"""
        # 确保数据结构完整
        if "items" not in data:
            data["items"] = []
        if "grid_columns" not in data:
            data["grid_columns"] = 4
        self._normalize_resource_paths(data)
        with self.path.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        self._dirty = True

    def _normalize_resource_paths(self, data: Dict) -> bool:
        """标准化常用设置中的随包图标、目标文件和工作目录。

        只处理资源选择器本来就限制在 WinBox 内的字段；用户手动设置到其他磁盘的
        工作目录保持原样，避免配置迁移时改变用户的系统操作位置。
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
            target_type = item.get("target_type", "")
            if target_type in {"bat", "ps1", "hta"}:
                original = item.get("target_path", "")
                normalized = normalize_app_resource_path(original, {"user_scripts"})
            elif target_type == "exe":
                original = item.get("target_path", "")
                normalized = normalize_app_resource_path(
                    original, {"bin", "images", "user_scripts", "themes", "config"}
                )
            else:
                continue
            if normalized != original:
                item["target_path"] = normalized
                changed = True
        return changed

    def _default_config(self) -> Dict:
        """返回默认配置"""
        return {
            "items": [],
            "grid_columns": 4,
        }

    def get_items(self) -> List[QuickSettingsItem]:
        """获取所有项目列表，按 sort_order 排序"""
        config = self.load()
        items = [self.item_class.from_dict(item_data) for item_data in config.get("items", [])]
        items.sort(key=lambda item: item.sort_order)
        return items

    def merge_imported_items(self, local_config: Dict, imported_items: List[Dict]):
        """按名称合并导入条目，并保留导入列表的分隔符归属。

        参数：local_config 是本机完整配置；imported_items 是分享包中的条目字典列表。
        返回值：``(merged_config, summary)``，summary 包含 replaced、added、ambiguous 数量。
        副作用：无，只返回深拷贝后的合并结果，不写入 JSON。
        调用限制：同名只在同一条目类型内合并；空名称分隔符和任一侧重名歧义条目始终追加，
        避免自动覆盖用户无法区分的分组。导入项永远保留本地 ID 和位置，新增项生成新 ID；
        新增操作会插入导入列表中前一个分隔符对应分组的末尾，而不是直接堆到列表末尾。
        """
        if not isinstance(imported_items, list):
            raise ValueError("导入的常用设置列表格式无效。")
        merged_config = copy.deepcopy(local_config)
        local_items = merged_config.get("items", [])
        if not isinstance(local_items, list):
            local_items = []
            merged_config["items"] = local_items

        # 先通过数据模型校验并标准化，避免把无效字段写入本机配置。
        normalized_imports = []
        for item_data in imported_items:
            if not isinstance(item_data, dict):
                raise ValueError("导入列表包含无效条目。")
            normalized_imports.append(self.item_class.from_dict(item_data).to_dict())

        local_index = {}
        for index, item_data in enumerate(local_items):
            key = self._merge_key(item_data)
            if key is not None:
                local_index.setdefault(key, []).append(index)

        summary = {"replaced": 0, "added": 0, "ambiguous": 0}
        matched_keys = set()
        # 新增操作按其导入时所在分隔符暂存，稍后插入本机对应分组的末尾。
        pending_ungrouped = []
        pending_by_separator_id = {}
        appended_new_group = []
        current_separator_id = None
        current_group_is_new = False

        for imported in normalized_imports:
            key = self._merge_key(imported)
            candidates = local_index.get(key, []) if key is not None else []
            if key is not None and len(candidates) == 1 and key not in matched_keys:
                local_item = local_items[candidates[0]]
                replacement = copy.deepcopy(imported)
                # 本地 ID 是拖拽顺序、运行状态和外部引用的稳定键，不能被外部包替换。
                replacement["id"] = local_item.get("id") or str(uuid.uuid4())
                replacement["sort_order"] = local_item.get("sort_order", candidates[0])
                local_items[candidates[0]] = replacement
                matched_keys.add(key)
                summary["replaced"] += 1
                if replacement.get("entry_type", "action") == "separator":
                    current_separator_id = replacement["id"]
                    current_group_is_new = False
                continue

            addition = copy.deepcopy(imported)
            addition["id"] = str(uuid.uuid4())
            summary["added"] += 1
            if key is not None and candidates:
                summary["ambiguous"] += 1

            if addition.get("entry_type", "action") == "separator":
                # 找不到可安全匹配的本机分隔符时，新分隔符及其后续项目一起追加，
                # 防止新项目被错误塞进无关分组。
                appended_new_group.append(addition)
                current_separator_id = addition["id"]
                current_group_is_new = True
                continue

            if current_group_is_new:
                appended_new_group.append(addition)
            elif current_separator_id:
                pending_by_separator_id.setdefault(current_separator_id, []).append(addition)
            else:
                pending_ungrouped.append(addition)

        # 重建本机顺序：未分类新增项进入第一个分隔符前；同组新增项进入该组末尾。
        merged_items = []
        active_separator_id = None
        inserted_ungrouped = False
        for item_data in local_items:
            if item_data.get("entry_type", "action") == "separator":
                if active_separator_id is None and not inserted_ungrouped:
                    merged_items.extend(pending_ungrouped)
                    inserted_ungrouped = True
                elif active_separator_id is not None:
                    merged_items.extend(pending_by_separator_id.get(active_separator_id, []))
                merged_items.append(item_data)
                active_separator_id = item_data.get("id")
            else:
                merged_items.append(item_data)

        if active_separator_id is None:
            if not inserted_ungrouped:
                merged_items.extend(pending_ungrouped)
        else:
            merged_items.extend(pending_by_separator_id.get(active_separator_id, []))
        merged_items.extend(appended_new_group)

        for index, item_data in enumerate(merged_items):
            item_data["sort_order"] = index
        merged_config["items"] = merged_items
        return merged_config, summary

    @staticmethod
    def _merge_key(item_data):
        """返回可安全自动合并的条目类型和规范化名称。"""
        entry_type = str(item_data.get("entry_type", "action") or "action")
        name = unicodedata.normalize("NFKC", str(item_data.get("name", "") or "")).strip().casefold()
        # 空名称分隔符仅表示视觉横线，没有可靠语义，不能和任意横线自动合并。
        if not name or entry_type not in ENTRY_TYPES:
            return None
        return entry_type, name

    def add_item(self, item: QuickSettingsItem) -> None:
        """添加新项目，并把新项目放到当前列表末尾。"""
        config = self.load()
        items = config.get("items", [])
        # 检查 ID 唯一性
        existing_ids = {item_data.get("id") for item_data in items}
        if item.id in existing_ids:
            raise ValueError(f"项目 ID 已存在: {item.id}")
        # 新项目不能沿用模型默认的 0，否则排序后会插到已有项目中间。
        item.sort_order = max((int(data.get("sort_order", -1)) for data in items), default=-1) + 1
        items.append(item.to_dict())
        config["items"] = items
        self.save(config)

    def add_item_after_separator(self, item: QuickSettingsItem, separator_id: str = None) -> None:
        """把快捷设置追加到指定分组的末尾。

        参数：item 是待添加的快捷设置；separator_id 是分组分隔符 ID；为空时表示
        第一个分隔符上方的未分类区域。
        返回值：无。
        副作用：写入 quick_settings.json，并把项目放在对应分组末尾。
        限制：separator_id 不为空时必须指向现有分隔符，不能把分隔符自身作为待添加项目。
        """
        if item.is_separator:
            raise ValueError("不能通过分组添加另一个分隔符")
        config = self.load()
        items = config.get("items", [])
        if separator_id is None:
            insert_index = next(
                (
                    index
                    for index, data in enumerate(items)
                    if data.get("entry_type", "action") == "separator"
                ),
                len(items),
            )
        else:
            separator_index = next(
                (
                    index
                    for index, data in enumerate(items)
                    if data.get("id") == separator_id
                    and data.get("entry_type", "action") == "separator"
                ),
                None,
            )
            if separator_index is None:
                raise ValueError(f"未找到分组分隔符: {separator_id}")
            insert_index = next(
                (
                    index
                    for index in range(separator_index + 1, len(items))
                    if items[index].get("entry_type", "action") == "separator"
                ),
                len(items),
            )

        item.sort_order = insert_index
        items.insert(insert_index, item.to_dict())
        for index, data in enumerate(items):
            data["sort_order"] = index
        config["items"] = items
        self.save(config)

    def update_item(self, item: QuickSettingsItem) -> None:
        """更新现有项目"""
        config = self.load()
        items = config.get("items", [])
        updated = False
        for i, item_data in enumerate(items):
            if item_data.get("id") == item.id:
                items[i] = item.to_dict()
                updated = True
                break
        if not updated:
            raise ValueError(f"未找到项目 ID: {item.id}")
        config["items"] = items
        self.save(config)

    def delete_item(self, item_id: str) -> None:
        """删除项目"""
        config = self.load()
        items = config.get("items", [])
        original_len = len(items)
        items = [item_data for item_data in items if item_data.get("id") != item_id]
        if len(items) == original_len:
            raise ValueError(f"未找到项目 ID: {item_id}")
        config["items"] = items
        self.save(config)

    def reorder_items(self, ordered_ids: List[str]) -> None:
        """根据提供的 ID 顺序重新排列项目"""
        config = self.load()
        items = config.get("items", [])
        item_map = {item_data.get("id"): item_data for item_data in items}
        reordered = []
        for idx, item_id in enumerate(ordered_ids):
            if item_id in item_map:
                item_data = item_map[item_id]
                item_data["sort_order"] = idx
                reordered.append(item_data)
        # 添加不在 ordered_ids 中的项目（保持原顺序）
        remaining = [item_data for item_data in items if item_data.get("id") not in ordered_ids]
        for item_data in remaining:
            item_data["sort_order"] = len(reordered)
            reordered.append(item_data)
        config["items"] = reordered
        self.save(config)

    def set_grid_columns(self, columns: int) -> None:
        """设置网格列数"""
        if columns < 1 or columns > 8:
            raise ValueError(f"网格列数必须在 1-8 之间，当前值: {columns}")
        config = self.load()
        config["grid_columns"] = columns
        self.save(config)

    def get_grid_columns(self) -> int:
        """获取网格列数"""
        config = self.load()
        return config.get("grid_columns", 4)

    def get_icon_size(self) -> int:
        """读取主界面图标尺寸；旧配置缺少该字段时使用第二档 64px。"""
        config = self.load()
        try:
            value = int(config.get("icon_size", DEFAULT_ICON_SIZE))
        except (TypeError, ValueError):
            value = DEFAULT_ICON_SIZE
        return min(ICON_SIZE_STEPS, key=lambda step: abs(step - value))

    def set_icon_size(self, size: int) -> None:
        """保存主界面图标尺寸，并归一到五个允许的刻度。"""
        normalized = min(ICON_SIZE_STEPS, key=lambda step: abs(step - int(size)))
        config = self.load()
        config["icon_size"] = normalized
        self.save(config)
