"""常用设置列表和单项预设的分享包服务。"""

import copy
from pathlib import Path

from modules.config_manager import resolve_portable_path
from modules.config_services.share_package_archive import SharePackageArchive, SharePackageArchiveError
from modules.config_services.software_item_tree import safe_export_name
from modules.config_services.import_summary import ImportSummary


class QuickSettingsSharePackageError(RuntimeError):
    """常用设置分享包处理失败。"""


class QuickSettingsSharePackageManager:
    """导入导出启动器集合配置和其依赖资源。

    子类通过覆盖包类型、扩展名、显示名称和资源字段，复用相同的归档、导入确认和
    资源恢复流程，避免常用设置与常用命令列表重复实现预设功能。
    """

    LIST_TYPE = "winboxquicklist"
    ITEM_TYPE = "winboxquickitem"
    LIST_SUFFIX = ".winboxquicklist"
    ITEM_SUFFIX = ".winboxquickitem"
    LIST_LABEL = "常用设置列表"
    ITEM_LABEL = "常用设置预设"
    RESOURCE_FIELDS = ("icon_path", "target_path")

    def __init__(
        self,
        manager,
        show_message,
        confirm,
        get_save_file_name,
        get_open_file_name,
    ):
        """保存配置管理器和 UI 文件选择回调。"""
        self.manager = manager
        self.archive = SharePackageArchive(resolve_portable_path)
        self.show_message = show_message
        self.confirm = confirm
        self.get_save_file_name = get_save_file_name
        self.get_open_file_name = get_open_file_name

    def export_list(self, parent, items, config):
        """导出完整启动器列表。"""
        file_path, _ = self.get_save_file_name(
            parent,
            f"导出{self.LIST_LABEL}",
            str(Path.home() / f"WinBox{self.LIST_LABEL}{self.LIST_SUFFIX}"),
            f"WinBox {self.LIST_LABEL} (*{self.LIST_SUFFIX})",
        )
        if not file_path:
            return False
        file_path = self._with_suffix(file_path, self.LIST_SUFFIX)
        try:
            resources = self._collect_resources(items)
            manifest = self.archive.base_manifest(self.LIST_TYPE)
            manifest["icon_size"] = config.get("icon_size", 64)
            manifest["grid_columns"] = config.get("grid_columns", 4)
            manifest["items"] = copy.deepcopy(items)
            manifest["resources"] = resources
            self.archive.write_package(file_path, manifest, resources)
        except (SharePackageArchiveError, QuickSettingsSharePackageError, ValueError) as error:
            self.show_message(parent, "导出失败", str(error))
            return False
        self.show_message(parent, "导出完成", f"已导出{self.LIST_LABEL}，包含资源文件：{len(resources)} 个。")
        return True

    def import_list(self, parent):
        """导入并按名称合并完整启动器列表，返回待保存配置和资源事务。

        参数：parent 是导入对话框父控件。
        返回值：成功时返回 ``(True, result)``；result 包含 merged_config、summary 和
        resource_transaction。失败或取消时返回 ``(False, None)``。
        副作用：会暂时写入导入资源；设置窗口点击取消时必须 rollback 该事务。
        调用限制：不覆盖本机 icon_size/grid_columns，避免外部预设改变用户界面偏好。
        """
        file_path, _ = self.get_open_file_name(
            parent,
            f"导入{self.LIST_LABEL}",
            str(Path.home()),
            f"WinBox {self.LIST_LABEL} (*{self.LIST_SUFFIX})",
        )
        if not file_path:
            return False, None
        warning = (
            f"导入会按名称合并当前{self.LIST_LABEL}。\n\n"
            "同类型同名项目会使用导入内容替换，但保留本机位置；不同名称项目会保留并追加。\n"
            "相同目标资源内容不同会暂时覆盖，本次设置点击“取消”可恢复旧资源。\n\n"
            "确定继续吗？"
        )
        if not self.confirm(parent, "确认导入", warning):
            return False, None
        try:
            manifest, transaction = self.archive.read_package(file_path, self.LIST_TYPE)
            items = manifest.get("items")
            if not isinstance(items, list):
                raise QuickSettingsSharePackageError(f"分享包里没有有效的{self.LIST_LABEL}。")
            merged_config, summary = self.manager.merge_imported_items(self.manager.load(), items)
            resource_summary = transaction.apply()
        except (SharePackageArchiveError, QuickSettingsSharePackageError, ValueError) as error:
            self.show_message(parent, "导入失败", str(error))
            return False, None
        self.show_message(
            parent,
            "导入完成",
            f"{ImportSummary.from_merge(summary).add_resources(resource_summary).format_message(self.LIST_LABEL)}\n\n"
            '点击设置窗口“确定”后才会保留本次资源和配置；点击“取消”会恢复旧资源。',
        )
        return True, {
            "config": merged_config,
            "summary": summary,
            "resource_transaction": transaction,
        }

    def export_item(self, parent, item_data):
        """导出单个启动器预设。"""
        name = str(item_data.get("name") or self.ITEM_LABEL)
        file_path, _ = self.get_save_file_name(
            parent,
            f"导出{self.ITEM_LABEL}",
            str(Path.home() / f"{safe_export_name(name)}_winbox{self.ITEM_LABEL}{self.ITEM_SUFFIX}"),
            f"WinBox {self.ITEM_LABEL} (*{self.ITEM_SUFFIX})",
        )
        if not file_path:
            return False
        file_path = self._with_suffix(file_path, self.ITEM_SUFFIX)
        try:
            resources = self._collect_resources([item_data])
            manifest = self.archive.base_manifest(self.ITEM_TYPE)
            manifest["item"] = copy.deepcopy(item_data)
            manifest["resources"] = resources
            self.archive.write_package(file_path, manifest, resources)
        except (SharePackageArchiveError, QuickSettingsSharePackageError) as error:
            self.show_message(parent, "导出失败", str(error))
            return False
        self.show_message(parent, "导出完成", f"已导出{self.ITEM_LABEL}，包含资源文件：{len(resources)} 个。")
        return True

    def import_item(self, parent):
        """导入单个启动器预设，返回待合并条目和资源事务。"""
        file_path, _ = self.get_open_file_name(
            parent,
            f"导入单个{self.ITEM_LABEL}",
            str(Path.home()),
            f"WinBox {self.ITEM_LABEL} (*{self.ITEM_SUFFIX})",
        )
        if not file_path:
            return False, None
        try:
            manifest, transaction = self.archive.read_package(file_path, self.ITEM_TYPE)
            item = manifest.get("item")
            if not isinstance(item, dict) or item.get("entry_type", "action") != "action":
                raise QuickSettingsSharePackageError(f"分享包里没有有效的{self.ITEM_LABEL}。")
            item = self.manager.item_class.from_dict(item).to_dict()
            resource_summary = transaction.apply()
        except (SharePackageArchiveError, QuickSettingsSharePackageError) as error:
            self.show_message(parent, "导入失败", str(error))
            return False, None
        self.show_message(
            parent,
            "导入完成",
            f"已读取{self.ITEM_LABEL}，保存时会按名称合并配置。\n"
            f"{ImportSummary().add_resources(resource_summary).format_message('配置')}\n\n"
            '同名项目会在保存前合并；点击设置窗口“取消”会恢复旧资源。',
        )
        return True, {"item": item, "resource_transaction": transaction}

    def _collect_resources(self, items):
        resources = []
        seen = set()
        for item in items:
            if not isinstance(item, dict) or item.get("entry_type", "action") != "action":
                continue
            for value in self._resource_values(item):
                try:
                    self.archive.add_resource(resources, seen, value)
                except SharePackageArchiveError as error:
                    raise QuickSettingsSharePackageError(str(error)) from error
        return resources

    def _resource_values(self, item):
        """返回当前条目需要随预设打包的资源路径。"""
        return (item.get(field) for field in self.RESOURCE_FIELDS)

    @staticmethod
    def _with_suffix(file_path, suffix):
        path = str(file_path)
        return path if path.lower().endswith(suffix) else path + suffix
