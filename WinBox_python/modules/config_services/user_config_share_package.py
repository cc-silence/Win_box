"""用户配置分享包：导出/导入全部用户设置和关联资源。

主要作用：将软件配置列表、更新设置、常用设置、快捷命令、常用文件五类用户配置
及其关联资源（脚本、图标、图片）打包为 .winboxusercfg 分享包。

调用方式：
- UserConfigSharePackageManager(managers..., callbacks...)
- export_user_config(parent)：弹出保存对话框，导出全部用户配置和资源。
- import_user_config(parent)：弹出打开对话框，读取、合并配置并恢复资源。

导入策略：
- 软件配置列表：按文件夹+名称合并（复用 merge_software_item_trees）。
- 常用设置/快捷命令：按名称合并（复用 merge_imported_items）。
- 更新设置：字段级合并（复用 merge_json_defaults）。
- 常用文件：弹窗让用户选择"合并"或"替换"。
- 资源文件：通过 SharePackageResourceTransaction 写入-提交/回滚。
"""

from __future__ import annotations

import copy
import json
import zipfile
from datetime import datetime
from pathlib import Path

from modules.config_manager import BASE_DIR
from .config_merge import merge_json_defaults
from .import_summary import ImportSummary
from .share_package_archive import SharePackageArchive, SharePackageArchiveError, SharePackageResourceTransaction


PACKAGE_TYPE = "winboxuserconfig"
SUFFIX = ".winboxusercfg"
VERSION = 1


class UserConfigSharePackageError(Exception):
    """用户配置分享包操作异常。"""


class UserConfigSharePackageManager:
    """用户配置分享包管理器。

    参数：
        software_items_manager：SoftwareItemsConfigManager 实例。
        update_settings_manager：UpdateSettingsManager 实例。
        quick_settings_manager：QuickSettingsManager 实例。
        command_items_manager：CommandItemsManager 实例。
        shortcut_files_manager：ShortcutFilesManager 实例。
        show_message：消息弹窗回调 (parent, title, message) -> None。
        confirm：确认弹窗回调 (parent, title, message) -> bool。
        get_save_file_name：保存文件对话框回调。
        get_open_file_name：打开文件对话框回调。
        ask_shortcut_files_mode：常用文件导入方式弹窗回调 (parent) -> str，返回 "merge" 或 "replace"。
        shortcut_files_merge：常用文件分享服务的合并回调，接收导入配置并返回 ``(config, summary)``。
    副作用：
        export_user_config 会写入磁盘文件；import_user_config 只读取和合并，不直接写盘。
    """

    def __init__(
        self,
        software_items_manager,
        update_settings_manager,
        quick_settings_manager,
        command_items_manager,
        shortcut_files_manager,
        show_message=None,
        confirm=None,
        get_save_file_name=None,
        get_open_file_name=None,
        ask_shortcut_files_mode=None,
        shortcut_files_merge=None,
    ):
        self.software_items_manager = software_items_manager
        self.update_settings_manager = update_settings_manager
        self.quick_settings_manager = quick_settings_manager
        self.command_items_manager = command_items_manager
        self.shortcut_files_manager = shortcut_files_manager
        self.show_message = show_message or (lambda *_: None)
        self.confirm = confirm or (lambda *_: True)
        self.get_save_file_name = get_save_file_name or (lambda *_: (None, None))
        self.get_open_file_name = get_open_file_name or (lambda *_: (None, None))
        # 常用文件导入方式弹窗回调，由 UI 层提供，返回 "merge" 或 "replace"
        self.ask_shortcut_files_mode = ask_shortcut_files_mode or (lambda *_: "merge")
        # merge_list 属于 ShortcutFilesSharePackageManager，而不是基础配置管理器。通过回调
        # 注入已有分享服务，避免用户配置导入复制一套常用文件的名称合并规则。
        self.shortcut_files_merge = shortcut_files_merge
        self.archive = SharePackageArchive(
            resolve_path=lambda p: Path(str(p).replace("{APP_DIR}", str(BASE_DIR))),
        )

    def export_user_config(self, parent):
        """导出全部用户配置和关联资源为 .winboxusercfg 分享包。

        返回值：True 表示导出成功，False 表示用户取消或导出失败。
        副作用：弹出文件保存对话框，写入 ZIP 文件。
        """
        file_path, _ = self.get_save_file_name(
            parent,
            "导出用户配置",
            str(Path.home() / "WinBox用户配置.winboxusercfg"),
            f"WinBox 用户配置 (*{SUFFIX})",
        )
        if not file_path:
            return False
        if not str(file_path).lower().endswith(SUFFIX):
            file_path = f"{file_path}{SUFFIX}"

        try:
            manifest, resources = self._build_manifest_and_resources()
            self._write_package(Path(file_path), manifest, resources)
        except Exception as error:
            self.show_message(parent, "导出失败", str(error))
            return False

        self.show_message(
            parent,
            "导出完成",
            f"已导出用户配置，包含 {len(resources)} 个资源文件。",
        )
        return True

    def import_user_config(self, parent):
        """从 .winboxusercfg 分享包导入并合并用户配置。

        返回值：(ok, result) 元组。ok 为 True 时 result 包含：
        {
            "software_items": list,       # 合并后的软件配置树
            "update_settings": dict,       # 合并后的更新设置
            "quick_settings_config": dict, # 合并后的常用设置配置
            "command_items_config": dict,  # 合并后的快捷命令配置
            "shortcut_files_config": dict, # 合并后的常用文件配置
            "shortcut_files_mode": str,    # "merge" 或 "replace"
            "resource_transaction": SharePackageResourceTransaction,
        }
        ok 为 False 时 result 为 None。
        副作用：弹出文件打开对话框；资源写入需调用方确认后 commit。
        """
        file_path, _ = self.get_open_file_name(
            parent,
            "导入用户配置",
            str(Path.home()),
            f"WinBox 用户配置 (*{SUFFIX})",
        )
        if not file_path:
            return False, None

        if not self.confirm(
            parent,
            "确认导入",
            "导入用户配置会按名称合并当前各分类配置。\n\n"
            "同名项目会使用导入内容替换，不同名项目会保留并追加。\n"
            "资源文件（脚本、图标等）相同内容跳过，不同内容暂时覆盖。\n\n"
            "常用文件列表需要选择合并方式。\n\n"
            "点击「确定」后继续，点击「取消」放弃本次导入。",
        ):
            return False, None

        try:
            manifest, resource_transaction = self._read_package(Path(file_path))
        except Exception as error:
            self.show_message(parent, "导入失败", str(error))
            return False, None

        try:
            result = self._merge_all_configs(manifest)
        except Exception as error:
            self.show_message(parent, "导入失败", f"配置合并出错：{error}")
            return False, None

        # 常用文件合并方式选择
        shortcut_mode = self.ask_shortcut_files_mode(parent)
        if shortcut_mode not in {"merge", "replace"}:
            return False, None
        try:
            if shortcut_mode == "merge":
                if self.shortcut_files_merge is None:
                    raise UserConfigSharePackageError("常用文件合并服务未初始化，无法导入用户配置。")
                shortcut_config, shortcut_summary = self.shortcut_files_merge(
                    result["shortcut_files_config"]
                )
            else:
                shortcut_config = result["shortcut_files_config"]
                shortcut_summary = {
                    "replaced": len([item for item in shortcut_config.get("items", []) if isinstance(item, dict)]),
                    "added": 0,
                }
        except Exception as error:
            self.show_message(parent, "导入失败", f"常用文件配置合并出错：{error}")
            return False, None
        result["shortcut_files_config"] = shortcut_config
        result["import_summary"].merge(ImportSummary.from_merge(shortcut_summary))

        # 尝试应用资源
        try:
            resource_summary = resource_transaction.apply()
        except Exception as error:
            self.show_message(parent, "导入失败", f"资源写入出错：{error}")
            return False, None

        result["shortcut_files_mode"] = shortcut_mode
        result["resource_transaction"] = resource_transaction
        result["import_summary"].add_resources(resource_summary)

        self.show_message(
            parent,
            "导入完成",
            f"{result['import_summary'].format_message('用户配置')}\n\n"
            '点击设置窗口"确定"后保留本次导入；点击"取消"可恢复所有旧资源和配置。',
        )
        return True, result

    def _build_manifest_and_resources(self):
        """收集全部用户配置和资源，返回 (manifest, resources)。"""
        resources = []
        seen = set()

        manifest = {
            "package_type": PACKAGE_TYPE,
            "version": VERSION,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }

        # 软件配置列表
        software_data = self.software_items_manager.load()
        manifest["software_items"] = software_data.get("items", [])
        manifest["software_ui_scale"] = software_data.get("ui_scale", 100)
        self._collect_software_resources(software_data.get("items", []), resources, seen)

        # 更新设置
        manifest["update_settings"] = self.update_settings_manager.load()

        # 常用设置
        qs_config = self.quick_settings_manager.load()
        manifest["quick_settings"] = qs_config
        self._collect_quick_settings_resources(qs_config.get("items", []), resources, seen)

        # 快捷命令
        cmd_config = self.command_items_manager.load()
        manifest["command_items"] = cmd_config
        self._collect_command_items_resources(cmd_config.get("items", []), resources, seen)

        # 常用文件
        sf_config = self.shortcut_files_manager.load()
        manifest["shortcut_files"] = sf_config
        self._collect_shortcut_files_resources(sf_config.get("items", []), resources, seen)

        # 导入端依赖此清单将 ZIP 内的 resources/ 文件恢复到原始相对位置。
        # 之前只写入了文件本体却遗漏清单，导致导入时无法识别任何资源。
        manifest["resources"] = resources
        return manifest, resources

    def _collect_software_resources(self, items, resources, seen):
        """收集软件配置列表中的脚本和图标资源。"""
        for node in self._walk_software_nodes(items or []):
            node_type = node.get("type")
            if node_type == "folder":
                self._add_resource(resources, seen, node.get("icon"))
                continue
            if node_type != "software":
                continue
            self._add_resource(resources, seen, node.get("icon"))
            self._add_resource(resources, seen, node.get("script"))
            update = node.get("update") if isinstance(node.get("update"), dict) else {}
            self._add_resource(resources, seen, update.get("update_script"))
            self._add_resource(resources, seen, update.get("post_script"))
            version_check = node.get("version_check") if isinstance(node.get("version_check"), dict) else {}
            self._add_resource(resources, seen, version_check.get("version_script"))

    def _collect_quick_settings_resources(self, items, resources, seen):
        """收集常用设置中的图标和目标文件资源。"""
        for item in items or []:
            if not isinstance(item, dict) or item.get("entry_type", "action") != "action":
                continue
            for field in ("icon_path", "target_path"):
                self._add_resource(resources, seen, item.get(field))

    def _collect_command_items_resources(self, items, resources, seen):
        """收集快捷命令中的图标和命令目标资源。"""
        for item in items or []:
            if not isinstance(item, dict) or item.get("entry_type", "action") != "action":
                continue
            self._add_resource(resources, seen, item.get("icon_path"))
            if item.get("command_mode") in {"bat", "hta", "exe"}:
                self._add_resource(resources, seen, item.get("command_text"))
                self._add_resource(resources, seen, item.get("fallback_command_text"))

    def _collect_shortcut_files_resources(self, items, resources, seen):
        """收集常用文件中的自定义图标资源（不复制目标文件/文件夹）。"""
        for item in items or []:
            if not isinstance(item, dict):
                continue
            self._add_resource(resources, seen, item.get("icon_path", ""))

    def _add_resource(self, resources, seen, portable_path):
        """安全追加一个资源，忽略不存在或重复的文件。"""
        text = str(portable_path or "").strip()
        if not text:
            return
        try:
            self.archive.add_resource(resources, seen, text)
        except SharePackageArchiveError:
            pass

    def _write_package(self, package_path, manifest, resources):
        """将 manifest 和资源写入 ZIP。"""
        package_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(package_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            for resource in resources:
                source = Path(str(resource["path"]).replace("{APP_DIR}", str(BASE_DIR)))
                if source.is_file():
                    archive.write(source, resource["archive_path"])

    def _read_package(self, package_path):
        """读取 ZIP 中的 manifest 和资源事务。"""
        with zipfile.ZipFile(package_path, "r") as archive:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            if manifest.get("package_type") != PACKAGE_TYPE:
                raise UserConfigSharePackageError("分享包类型不正确，请确认选择的是用户配置分享包。")
            resource_specs = manifest.get("resources", [])
            if not resource_specs:
                # 兼容旧版导出包：旧逻辑已写入 resources/ 文件，但遗漏 manifest 资源清单。
                resource_specs = self._infer_legacy_resource_specs(archive)
            resource_list = self._read_resources_from_archive(archive, resource_specs)
        return manifest, SharePackageResourceTransaction(resource_list)

    @staticmethod
    def _infer_legacy_resource_specs(archive):
        """从旧分享包的 resources/ ZIP 路径推导资源目标位置。

        参数：archive 是已打开的 ZIP 文件。
        返回值：资源清单列表，格式与新版 manifest["resources"] 一致。
        副作用：无。
        调用限制：仅用于缺少资源清单的旧包；目标仍会由 _resolve_target 做 APP_DIR 安全校验。
        """
        specs = []
        for archive_path in archive.namelist():
            if not archive_path.startswith("resources/") or archive_path.endswith("/"):
                continue
            relative_path = archive_path[len("resources/"):]
            if not relative_path:
                continue
            specs.append({
                "archive_path": archive_path,
                "path": "{APP_DIR}\\" + relative_path.replace("/", "\\"),
            })
        return specs

    def _read_resources_from_archive(self, archive, resource_specs):
        """从 ZIP 中读取资源文件列表，返回 [(target_path, content_bytes), ...]。"""
        if not isinstance(resource_specs, list):
            return []
        names = set(archive.namelist())
        restored = []
        for resource in resource_specs:
            if not isinstance(resource, dict):
                continue
            archive_path = str(resource.get("archive_path") or "")
            target_text = str(resource.get("path") or "")
            if not archive_path.startswith("resources/") or archive_path not in names:
                continue
            target = self._resolve_target(target_text)
            if target is None:
                continue
            with archive.open(archive_path, "r") as f:
                restored.append((target, f.read()))
        return restored

    def _resolve_target(self, portable_path):
        """将可移植路径解析为本地目标路径。"""
        text = str(portable_path or "").strip()
        if not text:
            return None
        resolved = Path(text.replace("{APP_DIR}", str(BASE_DIR)))
        # 安全检查：目标必须在程序目录内
        try:
            resolved.resolve(strict=False).relative_to(BASE_DIR.resolve(strict=False))
        except ValueError:
            return None
        return resolved

    def _merge_all_configs(self, manifest):
        """合并全部五类配置，返回合并后的数据 dict。"""
        from .software_item_tree import ensure_imported_positions, merge_software_item_trees

        result = {}

        # 软件配置列表
        imported_items = manifest.get("software_items", [])
        local_data = self.software_items_manager.load()
        local_items = local_data.get("items", [])
        merged_items, software_summary = merge_software_item_trees(local_items, imported_items)
        ensure_imported_positions(merged_items, self.update_settings_manager)
        result["software_items"] = merged_items
        result["software_ui_scale"] = manifest.get("software_ui_scale", local_data.get("ui_scale", 100))

        # 更新设置
        imported_update = manifest.get("update_settings", {})
        local_update = self.update_settings_manager.load()
        result["update_settings"] = merge_json_defaults(imported_update, local_update)

        # 常用设置
        imported_qs = manifest.get("quick_settings", {})
        local_qs = self.quick_settings_manager.load()
        imported_qs_items = imported_qs.get("items", []) if isinstance(imported_qs, dict) else []
        merged_qs, quick_settings_summary = self.quick_settings_manager.merge_imported_items(local_qs, imported_qs_items)
        result["quick_settings_config"] = merged_qs

        # 快捷命令
        imported_cmd = manifest.get("command_items", {})
        local_cmd = self.command_items_manager.load()
        imported_cmd_items = imported_cmd.get("items", []) if isinstance(imported_cmd, dict) else []
        merged_cmd, command_summary = self.command_items_manager.merge_imported_items(local_cmd, imported_cmd_items)
        result["command_items_config"] = merged_cmd

        # 常用文件在用户选择合并或替换方式后处理。
        imported_sf = manifest.get("shortcut_files", {})
        result["shortcut_files_config"] = imported_sf
        result["import_summary"] = (
            ImportSummary.from_merge(software_summary)
            .merge(ImportSummary.from_merge(quick_settings_summary))
            .merge(ImportSummary.from_merge(command_summary))
        )

        return result

    @staticmethod
    def _walk_software_nodes(items):
        """递归遍历软件配置树节点。"""
        for node in items:
            if not isinstance(node, dict):
                continue
            yield node
            if node.get("type") == "folder":
                yield from UserConfigSharePackageManager._walk_software_nodes(node.get("children", []))
