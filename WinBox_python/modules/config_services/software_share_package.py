import copy
from pathlib import Path

from modules.config_services.software_items_manager import SoftwareItemsConfigManager
from modules.config_services.share_package_archive import SharePackageArchive, SharePackageArchiveError


class SharePackageError(RuntimeError):
    """WinBox 分享包处理失败。

    主要作用：把导入、导出过程中的可预期错误统一成简短的中文提示。
    输入参数：message 是要显示给用户的错误原因。
    返回值：无。
    副作用：无，只作为异常类型区分。
    """


class SoftwareSharePackageManager:
    """软件下载项分享包管理器。

    主要作用：
    - 导出单个软件配置项为 .winboxappitem。
    - 导出整个软件配置列表为 .winboxapplist。
    - 导入时把包内资源复制回配置里写明的 {APP_DIR} 位置。

    输入参数：software_manager 是 SoftwareItemsConfigManager，用于解析和校验资源路径。
    返回值：实例对象。
    副作用：导出会写入分享包；导入会覆盖写回包内资源文件。
    """

    ITEM_TYPE = "winboxappitem"
    LIST_TYPE = "winboxapplist"
    VERSION = 1

    def __init__(self, software_manager: SoftwareItemsConfigManager):
        self.software_manager = software_manager
        self.archive = SharePackageArchive(self.software_manager.resolve_path)

    def export_item(self, item_data, package_path):
        """导出单个下载项分享包。

        输入参数：
            item_data: 一个 type=software 的下载项配置字典。
            package_path: 要写入的 .winboxappitem 文件路径。
        返回值：写入的资源数量。
        副作用：创建或覆盖分享包文件。
        """
        item = copy.deepcopy(item_data)
        if item.get("type") != "software":
            raise SharePackageError("只能导出单个下载项。")
        resources = self._collect_resources_from_items([item], include_folder_icons=False)
        manifest = self._base_manifest(self.ITEM_TYPE)
        manifest["item"] = item
        manifest["resources"] = resources
        self._write_package(package_path, manifest, resources)
        return len(resources)

    def export_list(self, items, ui_scale, package_path):
        """导出整个软件配置列表分享包。

        输入参数：items 是树状列表，ui_scale 是列表缩放值，package_path 是输出路径。
        返回值：写入的资源数量。
        副作用：创建或覆盖分享包文件。
        """
        tree_items = copy.deepcopy(items)
        resources = self._collect_resources_from_items(tree_items, include_folder_icons=True)
        manifest = self._base_manifest(self.LIST_TYPE)
        manifest["ui_scale"] = int(ui_scale)
        manifest["items"] = tree_items
        manifest["resources"] = resources
        self._write_package(package_path, manifest, resources)
        return len(resources)

    def import_item(self, package_path):
        """导入单个 .winboxappitem 分享包。

        输入参数：package_path 是用户选择的分享包路径。
        返回值：下载项配置字典。
        副作用：把包内资源覆盖写回本机对应目录。
        """
        manifest = self._read_package_and_restore_resources(package_path, self.ITEM_TYPE)
        item = manifest.get("item")
        if not isinstance(item, dict) or item.get("type") != "software":
            raise SharePackageError("分享包里没有有效的下载项配置。")
        return item

    def import_item_with_transaction(self, package_path):
        """只读取单项分享包并返回尚未写入资源的事务。

        参数：package_path 是 .winboxappitem 文件路径。
        返回值：``(item, transaction)``；item 为软件配置字典，transaction 尚未执行。
        副作用：只读取并校验 ZIP，不写资源、不保存配置。
        调用限制：调用方必须在软件项成功合并到树后 apply，设置取消时 rollback。
        """
        try:
            manifest, transaction = self.archive.read_package(package_path, self.ITEM_TYPE)
        except SharePackageArchiveError as error:
            raise SharePackageError(str(error)) from error
        item = manifest.get("item")
        if not isinstance(item, dict) or item.get("type") != "software":
            raise SharePackageError("分享包里没有有效的下载项配置。")
        return item, transaction

    def import_list(self, package_path):
        """导入整个 .winboxapplist 分享包。

        输入参数：package_path 是用户选择的分享包路径。
        返回值：包含 ui_scale 和 items 的字典。
        副作用：把包内资源覆盖写回本机对应目录。
        """
        manifest = self._read_package_and_restore_resources(package_path, self.LIST_TYPE)
        items = manifest.get("items")
        if not isinstance(items, list):
            raise SharePackageError("分享包里没有有效的软件列表。")
        return {"ui_scale": manifest.get("ui_scale", 100), "items": items}

    def import_list_with_transaction(self, package_path):
        """只读取整表分享包并返回待应用资源事务。

        参数：package_path 是 .winboxapplist 文件路径。
        返回值：``(data, transaction)``；data 包含 ui_scale 和 items，transaction 尚未写资源。
        副作用：只读取并校验 ZIP，不写入资源或配置。
        调用限制：调用方必须在合并数据成功后 apply，设置取消时 rollback、确定时 commit。
        """
        try:
            manifest, transaction = self.archive.read_package(package_path, self.LIST_TYPE)
        except SharePackageArchiveError as error:
            raise SharePackageError(str(error)) from error
        items = manifest.get("items")
        if not isinstance(items, list):
            raise SharePackageError("分享包里没有有效的软件列表。")
        return {"ui_scale": manifest.get("ui_scale", 100), "items": items}, transaction

    def _base_manifest(self, package_type):
        return SharePackageArchive.base_manifest(package_type)

    def _collect_resources_from_items(self, items, include_folder_icons):
        resources = []
        seen = set()
        for node in self._walk_nodes(items):
            if node.get("type") == "folder":
                if include_folder_icons:
                    self._add_resource(resources, seen, node.get("icon"))
                continue
            if node.get("type") != "software":
                continue
            self._add_resource(resources, seen, node.get("icon"))
            self._add_resource(resources, seen, node.get("script"))
            update = node.get("update") if isinstance(node.get("update"), dict) else {}
            self._add_resource(resources, seen, update.get("update_script"))
            self._add_resource(resources, seen, update.get("post_script"))
            version_check = node.get("version_check") if isinstance(node.get("version_check"), dict) else {}
            self._add_resource(resources, seen, version_check.get("version_script"))
        return resources

    def _walk_nodes(self, nodes):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            yield node
            if node.get("type") == "folder":
                yield from self._walk_nodes(node.get("children", []))

    def _add_resource(self, resources, seen, portable_path):
        text = str(portable_path or "").strip()
        if not text:
            return
        try:
            self.archive.add_resource(resources, seen, text)
        except SharePackageArchiveError as error:
            raise SharePackageError(str(error)) from error

    def _relative_to_app(self, path):
        try:
            return path.resolve(strict=False).relative_to(BASE_DIR.resolve(strict=False))
        except ValueError as exc:
            raise SharePackageError(f"资源必须位于 WinBox 程序目录内：{path}") from exc

    def _write_package(self, package_path, manifest, resources):
        try:
            self.archive.write_package(package_path, manifest, resources)
        except SharePackageArchiveError as error:
            raise SharePackageError(str(error)) from error

    def _read_package_and_restore_resources(self, package_path, expected_type):
        try:
            return self.archive.read_package_and_restore_resources(package_path, expected_type)
        except SharePackageArchiveError as error:
            raise SharePackageError(str(error)) from error
