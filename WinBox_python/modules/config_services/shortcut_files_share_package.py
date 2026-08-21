"""常用文件列表预设的导入导出服务。"""

import copy
import unicodedata
import uuid
from pathlib import Path

from modules.config_manager import resolve_portable_path
from modules.config_services.share_package_archive import SharePackageArchive, SharePackageArchiveError
from modules.config_services.import_summary import ImportSummary


class ShortcutFilesSharePackageManager:
    """导入导出常用文件配置和自定义图片图标。

    预设只携带网格布局、分组、名称、备注和位于 images 内的显示图标。用户选择的目标
    文件或文件夹是外部依赖，绝不复制进 ZIP，也不会在导入时自动创建或覆盖。
    """

    PACKAGE_TYPE = "winboxshortcutfiles"
    SUFFIX = ".winboxfilelist"

    def __init__(self, manager, show_message, confirm, get_save_file_name, get_open_file_name):
        """保存配置管理器和由设置窗口提供的主题化 UI 回调。"""
        self.manager = manager
        self.archive = SharePackageArchive(resolve_portable_path)
        self.show_message = show_message
        self.confirm = confirm
        self.get_save_file_name = get_save_file_name
        self.get_open_file_name = get_open_file_name

    def export_list(self, parent):
        """导出完整常用文件列表，不打包真实目标文件或文件夹。"""
        file_path, _ = self.get_save_file_name(
            parent,
            "导出常用文件列表",
            str(Path.home() / f"WinBox常用文件{self.SUFFIX}"),
            f"WinBox 常用文件列表 (*{self.SUFFIX})",
        )
        if not file_path:
            return False
        if not file_path.lower().endswith(self.SUFFIX):
            file_path += self.SUFFIX
        config = self.manager.load()
        try:
            resources = self._collect_icon_resources(config.get("items", []))
            manifest = self.archive.base_manifest(self.PACKAGE_TYPE)
            manifest["config"] = copy.deepcopy(config)
            manifest["resources"] = resources
            manifest["external_resources_note"] = "目标文件和文件夹未包含在预设包中。"
            self.archive.write_package(file_path, manifest, resources)
        except SharePackageArchiveError as error:
            self.show_message(parent, "导出失败", str(error))
            return False
        self.show_message(parent, "导出完成", f"已导出常用文件列表和 {len(resources)} 个自定义图标。目标文件和文件夹未被复制。")
        return True

    def import_list(self, parent):
        """读取预设并暂存图片图标，返回待写入的完整配置和资源事务。

        资源只在设置窗口确认前临时写入；调用方必须登记事务，取消设置时才可以完整恢复。
        """
        file_path, _ = self.get_open_file_name(
            parent,
            "导入常用文件列表",
            str(Path.home()),
            f"WinBox 常用文件列表 (*{self.SUFFIX})",
        )
        if not file_path:
            return False, None
        if not self.confirm(parent, "确认导入", "导入会替换当前常用文件列表和所有分组。目标文件和文件夹不会从预设包复制，确定继续吗？"):
            return False, None
        try:
            manifest, transaction = self.archive.read_package(file_path, self.PACKAGE_TYPE)
            config = manifest.get("config")
            if not isinstance(config, dict):
                raise SharePackageArchiveError("分享包没有有效的常用文件列表配置。")
            resource_summary = transaction.apply()
        except SharePackageArchiveError as error:
            self.show_message(parent, "导入失败", str(error))
            return False, None
        summary = ImportSummary(
            replaced=len([item for item in config.get("items", []) if isinstance(item, dict)])
        ).add_resources(resource_summary)
        self.show_message(
            parent,
            "导入完成",
            f"{summary.format_message('常用文件配置')}\n\n"
            "已暂存常用文件列表。缺失的目标文件或文件夹会在网格中禁用并提示处理方式；"
            "点击设置窗口“取消”会恢复旧配置和图标资源。",
        )
        return True, {
            "config": config,
            "resource_transaction": transaction,
            "import_summary": summary,
        }

    def merge_list(self, imported_config):
        """按显示名称合并导入的常用文件配置，并保留导入布局。

        参数：imported_config 是从分享包读取的完整配置 dict。
        返回值：``(合并后的配置, summary)``。summary 记录项目新增和替换数量。
        合并策略：
        - 分组按名称合并：同名分组合并 item_ids，不同名分组追加。
        - 项目按名称合并：同名项目替换内容（保留本地 id），不同名项目追加。
        - 名称比较忽略大小写和全半角；不比较 target_path，因此改名后的同一路径会作为新项目导入。
        """
        if not isinstance(imported_config, dict):
            raise ValueError("导入的常用文件配置格式无效。")

        local_config = copy.deepcopy(self.manager.load())
        summary = {"added": 0, "replaced": 0, "ambiguous": 0}
        local_items = [item for item in local_config.get("items", []) if isinstance(item, dict)]
        imported_items = [item for item in imported_config.get("items", []) if isinstance(item, dict)]
        local_groups = [group for group in local_config.get("groups", []) if isinstance(group, dict)]
        imported_groups = [group for group in imported_config.get("groups", []) if isinstance(group, dict)]

        def name_key(value):
            return unicodedata.normalize("NFKC", str(value or "")).strip().casefold()

        # 只自动替换唯一同名项目；重名时保留双方，避免覆盖用户无法区分的项目。
        local_by_name = {}
        for index, item in enumerate(local_items):
            key = name_key(item.get("name"))
            if key:
                local_by_name.setdefault(key, []).append(index)

        source_item_id_map = {}
        new_item_ids = set()
        for imported_item in imported_items:
            source_id = str(imported_item.get("id") or "")
            key = name_key(imported_item.get("name"))
            candidates = local_by_name.get(key, []) if key else []
            if key and len(candidates) == 1:
                local_index = candidates[0]
                local_id = str(local_items[local_index].get("id") or uuid.uuid4())
                replacement = copy.deepcopy(imported_item)
                replacement["id"] = local_id
                local_items[local_index] = replacement
                summary["replaced"] += 1
                if source_id:
                    source_item_id_map[source_id] = local_id
                continue

            addition = copy.deepcopy(imported_item)
            new_id = str(uuid.uuid4())
            addition["id"] = new_id
            local_items.append(addition)
            summary["added"] += 1
            new_item_ids.add(new_id)
            if source_id:
                source_item_id_map[source_id] = new_id

        # 按名称匹配分组；同名分组只接收本次新增项目，避免移动本机已有项目。
        local_groups_by_name = {}
        for group in local_groups:
            key = name_key(group.get("name"))
            if key:
                local_groups_by_name.setdefault(key, []).append(group)

        source_group_id_map = {}
        assigned_new_ids = set()
        appended_group_ids = []
        for imported_group in imported_groups:
            source_group_id = str(imported_group.get("id") or "")
            key = name_key(imported_group.get("name"))
            member_ids = [
                source_item_id_map[str(item_id)]
                for item_id in imported_group.get("item_ids", [])
                if str(item_id) in source_item_id_map
                and source_item_id_map[str(item_id)] in new_item_ids
            ]
            candidates = local_groups_by_name.get(key, []) if key else []
            if key and len(candidates) == 1:
                target_group = candidates[0]
                existing = set(target_group.get("item_ids", []))
                for item_id in member_ids:
                    if item_id not in existing:
                        target_group.setdefault("item_ids", []).append(item_id)
                        existing.add(item_id)
                    assigned_new_ids.add(item_id)
                if source_group_id:
                    source_group_id_map[source_group_id] = target_group.get("id", "")
                continue

            if not member_ids:
                continue
            target_group = {
                "id": str(uuid.uuid4()),
                "name": str(imported_group.get("name") or "新分组").strip(),
                "item_ids": member_ids,
            }
            local_groups.append(target_group)
            appended_group_ids.append(target_group["id"])
            assigned_new_ids.update(member_ids)
            if source_group_id:
                source_group_id_map[source_group_id] = target_group["id"]

        # 新增根项目和新增分组按导入 root_order 追加；剩余项目再补到根网格末尾。
        root_order = list(local_config.get("root_order", []))
        for source_id in imported_config.get("root_order", []):
            source_key = str(source_id)
            target_item_id = source_item_id_map.get(source_key)
            target_group_id = source_group_id_map.get(source_key)
            if target_item_id in new_item_ids and target_item_id not in assigned_new_ids:
                if target_item_id not in root_order:
                    root_order.append(target_item_id)
            elif target_group_id in appended_group_ids and target_group_id not in root_order:
                root_order.append(target_group_id)
        for item_id in new_item_ids:
            if item_id not in assigned_new_ids and item_id not in root_order:
                root_order.append(item_id)
        for group_id in appended_group_ids:
            if group_id not in root_order:
                root_order.append(group_id)

        local_config["items"] = local_items
        local_config["groups"] = local_groups
        local_config["root_order"] = root_order
        return local_config, summary

    def _collect_icon_resources(self, items):
        resources = []
        seen = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            self.archive.add_resource(resources, seen, item.get("icon_path", ""))
        return resources
