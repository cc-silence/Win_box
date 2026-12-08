"""常用文件列表的数据模型和配置管理器。"""

import json
import uuid
from pathlib import Path

from modules.config_manager import BASE_DIR, make_portable_path, normalize_app_resource_path, resolve_portable_path


SHORTCUT_FILES_FILE = BASE_DIR / "config" / "shortcut_files.json"
TARGET_TYPES = {"file", "folder"}


class ShortcutFileItem:
    """一条常用文件或文件夹的显示配置。

    参数：name 是 WinBox 内显示名称；target_type 和 target_path 指向用户原有资源；icon_path
    是可选的显示图标覆盖路径；notes 是悬停说明。
    返回值：ShortcutFileItem 实例。
    副作用：只修改内存数据，保存由 ShortcutFilesManager 负责。
    调用限制：名称和目标路径不能为空；本模型绝不改名、移动或复制目标资源。
    """

    def __init__(self, name, target_type, target_path, icon_path="", notes="", item_id=None):
        if target_type not in TARGET_TYPES:
            raise ValueError("目标类型只能是文件或文件夹。")
        if not str(name or "").strip():
            raise ValueError("显示名称不能为空。")
        if not str(target_path or "").strip():
            raise ValueError("目标路径不能为空。")
        self.id = item_id or str(uuid.uuid4())
        self.name = str(name).strip()
        self.target_type = target_type
        self.target_path = str(target_path).strip()
        self.icon_path = str(icon_path or "").strip()
        self.notes = str(notes or "").strip()

    def to_dict(self):
        """转换为可写入 shortcut_files.json 的字典。"""
        return {
            "id": self.id,
            "name": self.name,
            "target_type": self.target_type,
            "target_path": self.target_path,
            "icon_path": self.icon_path,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data):
        """从配置字典恢复项目，缺失字段使用安全默认值。"""
        return cls(
            item_id=data.get("id"),
            name=data.get("name", ""),
            target_type=data.get("target_type", "file"),
            target_path=data.get("target_path", ""),
            icon_path=data.get("icon_path", ""),
            notes=data.get("notes", ""),
        )

    def resolve_target_path(self):
        """解析目标真实路径；不创建也不校验资源。"""
        return resolve_portable_path(self.target_path)

    def resolve_icon_path(self):
        """解析自定义显示图标真实路径；不创建也不校验资源。"""
        return resolve_portable_path(self.icon_path)


class ShortcutFileGroup:
    """常用文件的一层显示分组。

    参数：name 是 WinBox 内显示组名；item_ids 是按显示顺序保存的成员 ID。
    返回值：ShortcutFileGroup 实例。
    副作用：只保存内存数据；管理器负责写入配置。
    调用限制：分组只允许收纳普通项目，不允许嵌套分组。
    """

    def __init__(self, name, item_ids=None, group_id=None):
        if not str(name or "").strip():
            raise ValueError("分组名称不能为空。")
        self.id = group_id or str(uuid.uuid4())
        self.name = str(name).strip()
        self.item_ids = list(item_ids or [])

    def to_dict(self):
        """转换为配置字典。"""
        return {"id": self.id, "name": self.name, "item_ids": self.item_ids}

    @classmethod
    def from_dict(cls, data):
        """从配置字典恢复分组。"""
        return cls(data.get("name", ""), data.get("item_ids", []), data.get("id"))


class ShortcutFilesManager:
    """管理常用文件列表、根网格顺序和一层分组关系。

    配置把项目数据和网格布局分开保存，拖拽合组时只改 root_order/groups，不会丢失项目
    的显示名称、备注或图标覆盖配置。
    """

    def __init__(self, path=SHORTCUT_FILES_FILE):
        """创建管理器；path 可在测试时替换为临时 JSON 文件。"""
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._dirty = False

    def is_dirty(self):
        """返回自上次 clear_dirty() 以来是否有编辑操作写入过磁盘。"""
        return self._dirty

    def clear_dirty(self):
        """重置 dirty 标记，由设置窗口确定后调用。"""
        self._dirty = False

    def default_config(self):
        """返回空的、结构完整的默认配置。"""
        return {"version": 1, "root_order": [], "groups": [], "items": []}

    def load(self):
        """读取并清理配置；损坏配置回退为空结构，避免界面启动崩溃。"""
        if not self.path.is_file():
            return self.default_config()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return self.default_config()
        if not isinstance(data, dict):
            return self.default_config()
        result = self.default_config()
        result.update({key: data.get(key, result[key]) for key in result})
        if not isinstance(result["items"], list) or not isinstance(result["groups"], list) or not isinstance(result["root_order"], list):
            return self.default_config()
        normalized = self._normalized(result)
        if self._normalize_resource_paths(normalized):
            self.save(normalized)
        return normalized

    def save(self, config):
        """校正布局引用后以 UTF-8 保存；只写配置，不处理目标资源。"""
        normalized = self._normalized(config)
        self._normalize_resource_paths(normalized)
        self.path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
        self._dirty = True

    @staticmethod
    def _normalize_resource_paths(config):
        """把常用文件的自定义图标恢复为当前 WinBox 的 images 路径。

        target_path 是用户外部文件或文件夹，不能跨机器自动猜测；只迁移资源选择器
        强制位于 images 的 icon_path，避免错误改写用户真正要打开的目标。
        """

        changed = False
        for item in config.get("items", []):
            if not isinstance(item, dict):
                continue
            original = item.get("icon_path", "")
            normalized = normalize_app_resource_path(original, {"images"})
            if normalized != original:
                item["icon_path"] = normalized
                changed = True
        return changed

    def get_items(self, config=None):
        """返回 ID 到项目模型的映射，忽略损坏项目。

        ``config`` 用于调用方复用同一份已读取快照；省略时保持原行为，每次从磁盘读取。
        """
        result = {}
        source = self.load() if config is None else config
        for data in source.get("items", []):
            try:
                item = ShortcutFileItem.from_dict(data)
            except ValueError:
                continue
            result[item.id] = item
        return result

    def get_groups(self, config=None):
        """返回 ID 到分组模型的映射，忽略损坏分组。

        ``config`` 用于调用方复用同一份已读取快照；省略时保持原行为，每次从磁盘读取。
        """
        result = {}
        source = self.load() if config is None else config
        for data in source.get("groups", []):
            try:
                group = ShortcutFileGroup.from_dict(data)
            except ValueError:
                continue
            result[group.id] = group
        return result

    def add_item(self, item, parent_group_id=None):
        """添加项目到根网格或指定分组；目标是否存在由资源服务在保存前校验。"""
        config = self.load()
        if any(data.get("id") == item.id for data in config["items"]):
            raise ValueError("常用文件项目 ID 已存在。")
        config["items"].append(item.to_dict())
        if parent_group_id:
            group = self._find_group(config, parent_group_id)
            if group is None:
                raise ValueError("目标分组不存在。")
            group["item_ids"].append(item.id)
        else:
            config["root_order"].append(item.id)
        self.save(config)

    def update_item(self, item):
        """更新显示元数据，不改变项目当前所在根网格或分组位置。"""
        config = self.load()
        for index, data in enumerate(config["items"]):
            if data.get("id") == item.id:
                config["items"][index] = item.to_dict()
                self.save(config)
                return
        raise ValueError("未找到要更新的常用文件项目。")

    def delete_item(self, item_id):
        """删除项目并同步移除所有布局引用；空分组会自动删除。"""
        config = self.load()
        if not any(data.get("id") == item_id for data in config["items"]):
            raise ValueError("未找到要删除的常用文件项目。")
        config["items"] = [data for data in config["items"] if data.get("id") != item_id]
        config["root_order"] = [node_id for node_id in config["root_order"] if node_id != item_id]
        for group in config["groups"]:
            group["item_ids"] = [member_id for member_id in group.get("item_ids", []) if member_id != item_id]
        self.save(config)

    def create_group_from_items(self, first_item_id, second_item_id, name=None):
        """把两个根网格项目合并为一个分组，返回新建 ShortcutFileGroup。"""
        config = self.load()
        root = config["root_order"]
        if first_item_id == second_item_id or first_item_id not in root or second_item_id not in root:
            raise ValueError("只能合并根网格中的两个不同项目。")
        item_map = {data.get("id"): data for data in config["items"]}
        if first_item_id not in item_map or second_item_id not in item_map:
            raise ValueError("要合并的项目不存在。")
        group = ShortcutFileGroup(name or item_map[first_item_id].get("name", "新分组"), [first_item_id, second_item_id])
        first_index = min(root.index(first_item_id), root.index(second_item_id))
        root = [node_id for node_id in root if node_id not in {first_item_id, second_item_id}]
        root.insert(first_index, group.id)
        config["root_order"] = root
        config["groups"].append(group.to_dict())
        self.save(config)
        return group

    def move_item(self, item_id, destination_group_id=None, before_id=None):
        """把项目移到根网格或目标分组，并按 before_id 插入；不支持分组嵌套。"""
        config = self.load()
        if not any(data.get("id") == item_id for data in config["items"]):
            raise ValueError("要移动的常用文件项目不存在。")
        config["root_order"] = [node_id for node_id in config["root_order"] if node_id != item_id]
        for group in config["groups"]:
            group["item_ids"] = [member_id for member_id in group.get("item_ids", []) if member_id != item_id]
        destination = config["root_order"]
        if destination_group_id:
            group = self._find_group(config, destination_group_id)
            if group is None:
                raise ValueError("目标分组不存在。")
            destination = group["item_ids"]
        index = destination.index(before_id) if before_id in destination else len(destination)
        destination.insert(index, item_id)
        self.save(config)

    def rename_group(self, group_id, name):
        """修改分组显示名称，不改内部项目和外部资源。"""
        config = self.load()
        group = self._find_group(config, group_id)
        if group is None:
            raise ValueError("未找到要重命名的分组。")
        group["name"] = ShortcutFileGroup(name).name
        self.save(config)

    def dissolve_group(self, group_id):
        """解散分组并按原组位置把内部项目放回根网格。"""
        config = self.load()
        group = self._find_group(config, group_id)
        if group is None:
            raise ValueError("未找到要解散的分组。")
        index = config["root_order"].index(group_id) if group_id in config["root_order"] else len(config["root_order"])
        config["root_order"] = [node_id for node_id in config["root_order"] if node_id != group_id]
        config["root_order"][index:index] = group.get("item_ids", [])
        config["groups"] = [data for data in config["groups"] if data.get("id") != group_id]
        self.save(config)

    @staticmethod
    def _find_group(config, group_id):
        return next((group for group in config["groups"] if group.get("id") == group_id), None)

    def _normalized(self, config):
        """移除失效引用和空分组，保证一层分组布局始终一致。"""
        result = self.default_config()
        result["version"] = 1
        result["items"] = [data for data in config.get("items", []) if isinstance(data, dict) and data.get("id")]
        item_ids = {data["id"] for data in result["items"]}
        assigned = set()
        groups = []
        for data in config.get("groups", []):
            if not isinstance(data, dict) or not data.get("id") or not str(data.get("name") or "").strip():
                continue
            members = [item_id for item_id in data.get("item_ids", []) if item_id in item_ids and item_id not in assigned]
            if not members:
                continue
            assigned.update(members)
            groups.append({"id": data["id"], "name": str(data["name"]).strip(), "item_ids": members})
        group_ids = {group["id"] for group in groups}
        root = []
        for node_id in config.get("root_order", []):
            if node_id in group_ids or (node_id in item_ids and node_id not in assigned):
                if node_id not in root:
                    root.append(node_id)
        root.extend(item_id for item_id in item_ids if item_id not in assigned and item_id not in root)
        root.extend(group_id for group_id in group_ids if group_id not in root)
        result["groups"] = groups
        result["root_order"] = root
        return result
