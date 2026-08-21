"""软件配置列表导入/导出服务

主要作用：把软件配置树导出为 .winboxapplist/.winboxappitem 分享包，
以及从分享包或旧 JSON 文件导入到当前窗口。

调用方式：
    创建 SoftwareItemImporterExporter 实例，传入所需管理器和 UI 回调。
    然后调用 export_items(parent)、import_items(parent) 等方法。
"""

import json
from pathlib import Path

from ..config_services.software_item_tree import (
    ensure_imported_positions,
    flatten_tree_to_two_levels,
    prepare_software_item,
    prepare_software_items_tree,
    merge_software_item_trees,
    safe_export_name,
)
from .import_summary import ImportSummary

class SoftwareItemImporterExporter:
    """软件配置列表导入/导出服务。

    主要作用：集中管理 .winboxapplist/.winboxappitem 分享包的导入导出，
    以及兼容旧 JSON 格式的导入。不直接修改窗口控件，而是返回导入数据
    让调用方自行应用到界面控件上。

    参数：
        software_items_manager: SoftwareItemsConfigManager 实例
        share_package_manager: SoftwareSharePackageManager 实例
        update_settings_manager: UpdateSettingsManager 实例
    """

    def __init__(
        self,
        software_items_manager,
        share_package_manager,
        update_settings_manager,
        show_message=None,
        confirm=None,
        get_save_file_name=None,
        get_open_file_name=None,
        get_open_file_names=None,
    ):
        """创建导入导出服务。

        参数：
            software_items_manager: 软件配置管理器。
            share_package_manager: 分享包导入导出管理器。
            update_settings_manager: 更新设置管理器。
            show_message: UI 层注入的消息弹窗回调，签名为 (parent, title, message) -> None。
            confirm: UI 层注入的确认弹窗回调，签名为 (parent, title, message) -> bool。
            get_save_file_name: UI 层注入的保存文件选择回调。
            get_open_file_name: UI 层注入的打开单个文件回调。
            get_open_file_names: UI 层注入的打开多个文件回调。
        副作用：只保存依赖引用，不读写文件、不显示弹窗。
        """
        self.software_items_manager = software_items_manager
        self.share_package_manager = share_package_manager
        self.update_settings_manager = update_settings_manager
        self.show_message = show_message
        self.confirm = confirm
        self.get_save_file_name = get_save_file_name
        self.get_open_file_name = get_open_file_name
        self.get_open_file_names = get_open_file_names

    def _show_message(self, parent, title, message):
        """显示项目统一风格消息弹窗。

        输入参数：parent 是父窗口，title/message 是弹窗内容。
        返回值：无。
        副作用：只显示模态弹窗，不修改导入导出数据。
        """
        if self.show_message is None:
            raise RuntimeError("SoftwareItemImporterExporter 需要 UI 层传入 show_message 回调。")
        self.show_message(parent, title, message)

    def _confirm(self, parent, title, message):
        """显示项目统一风格确认弹窗。

        输入参数：parent 是父窗口，title/message 是弹窗内容。
        返回值：用户点击确定返回 True，否则返回 False。
        副作用：只显示模态弹窗，不直接修改配置或文件。
        """
        if self.confirm is None:
            raise RuntimeError("SoftwareItemImporterExporter 需要 UI 层传入 confirm 回调。")
        return bool(self.confirm(parent, title, message))

    def _get_save_file_name(self, parent, title, start_path, file_filter):
        """通过 UI 层回调选择保存路径，避免服务层直接依赖 QFileDialog。"""
        if self.get_save_file_name is None:
            raise RuntimeError("SoftwareItemImporterExporter 需要 UI 层传入 get_save_file_name 回调。")
        return self.get_save_file_name(parent, title, start_path, file_filter)

    def _get_open_file_name(self, parent, title, start_path, file_filter):
        """通过 UI 层回调选择单个导入文件。"""
        if self.get_open_file_name is None:
            raise RuntimeError("SoftwareItemImporterExporter 需要 UI 层传入 get_open_file_name 回调。")
        return self.get_open_file_name(parent, title, start_path, file_filter)

    def _get_open_file_names(self, parent, title, start_path, file_filter):
        """通过 UI 层回调选择多个导入文件。"""
        if self.get_open_file_names is None:
            raise RuntimeError("SoftwareItemImporterExporter 需要 UI 层传入 get_open_file_names 回调。")
        return self.get_open_file_names(parent, title, start_path, file_filter)

    def export_items(self, parent, items, ui_scale):
        """导出整个软件配置列表为 .winboxapplist 分享包。

        参数：
            parent: 用于弹窗的父窗口
            items: 当前窗口导出的软件配置树纯数据
            ui_scale: 当前软件配置树缩放值
        返回：
            成功返回 True，失败（用户取消或出错）返回 False
        """
        self.software_items_manager.ensure_user_resource_docs()
        file_path, _ = self._get_save_file_name(
            parent,
            "导出软件配置列表",
            str(Path.home() / "WinBox软件配置列表.winboxapplist"),
            "WinBox 软件配置列表 (*.winboxapplist)",
        )
        if not file_path:
            return False
        if not str(file_path).lower().endswith(".winboxapplist"):
            file_path = f"{file_path}.winboxapplist"
        try:
            prepared_items = prepare_software_items_tree(
                items, self.software_items_manager
            )
            resource_count = self.share_package_manager.export_list(
                prepared_items,
                self.software_items_manager.clamp_ui_scale(ui_scale),
                file_path,
            )
        except (ValueError, Exception) as error:
            self._show_message(parent, "导出失败", str(error))
            return False
        self._show_message(
            parent,
            "导出完成",
            f"已导出软件配置列表分享包（.winboxapplist）。\n\n包含资源文件：{resource_count} 个。",
        )
        return True

    def import_items(self, parent, local_items):
        """从 .winboxapplist 或 .json 导入软件配置列表。

        参数：
            parent: 用于弹窗的父窗口
        返回：
            (result, data) 元组，result 为 True 时 data 是导入的数据字典，
            result 为 False 时 data 为 None。
        调用方需要根据 data 更新界面控件状态。
        """
        file_path, _ = self._get_open_file_name(
            parent,
            "导入软件配置列表",
            str(Path.home()),
            "WinBox 软件配置列表 (*.winboxapplist);;JSON 软件列表 (*.json)",
        )
        if not file_path:
            return False, None

        if Path(file_path).suffix.lower() == ".json":
            return self._import_legacy_json(parent, file_path, local_items)

        warning = (
            "导入会按文件夹层级和名称合并当前软件配置列表。\n\n"
            "同一文件夹内同名软件会使用导入内容替换，但保留本机位置；不同名称软件会保留并追加。\n"
            "相同目标资源内容不同会暂时覆盖，点击设置窗口“取消”可恢复旧资源。\n\n"
            "确定继续导入吗？"
        )
        if not self._confirm(parent, "确认导入", warning):
            return False, None

        try:
            data, transaction = self.share_package_manager.import_list_with_transaction(file_path)
            merged_items, summary = merge_software_item_trees(local_items, data.get("items", []))
            ensure_imported_positions(merged_items, self.update_settings_manager)
            resource_summary = transaction.apply()
        except Exception as error:
            self._show_message(parent, "导入失败", str(error))
            return False, None

        import_result = {
            "items": merged_items,
            "resource_transaction": transaction,
            "summary": summary,
            "import_summary": ImportSummary.from_merge(summary).add_resources(resource_summary),
        }
        self._show_message(
            parent,
            "导入完成",
            f"{import_result['import_summary'].format_message('软件配置')}\n\n"
            '点击设置窗口“确定”后才会保留本次资源和配置；点击“取消”会恢复旧资源。',
        )
        return True, import_result

    def export_single_item(self, parent, item_data):
        """导出单个下载项为 .winboxappitem 分享包。

        参数：
            parent: 用于弹窗的父窗口
            item_data: 单个下载项的配置字典
        返回：
            成功返回 True，失败返回 False
        """
        try:
            prepared = prepare_software_item(dict(item_data), self.software_items_manager)
        except ValueError as error:
            self._show_message(parent, "导出失败", str(error))
            return False

        safe_name = safe_export_name(prepared.get("name") or "下载项")
        file_path, _ = self._get_save_file_name(
            parent,
            "导出下载项配置",
            str(Path.home() / f"{safe_name}_winbox软件项.winboxappitem"),
            "WinBox 软件配置项 (*.winboxappitem)",
        )
        if not file_path:
            return False
        if not str(file_path).lower().endswith(".winboxappitem"):
            file_path = f"{file_path}.winboxappitem"

        try:
            resource_count = self.share_package_manager.export_item(prepared, file_path)
        except Exception as error:
            self._show_message(parent, "导出失败", str(error))
            return False

        self._show_message(parent, "导出完成", f"已导出下载项分享包。\n\n包含资源文件：{resource_count} 个。")
        return True

    def import_item_packages(self, parent, add_imported_software):
        """批量导入 .winboxappitem 软件配置项分享包。

        参数：
            parent: 用于弹窗的父窗口
            add_imported_software: UI 层注入的合并下载项回调，签名为 (item, transaction) -> bool。
        返回：
            True 表示至少有一个导入成功，False 表示没有导入任何内容
        """
        file_paths, _ = self._get_open_file_names(
            parent,
            "导入下载项分享包",
            str(Path.home()),
            "WinBox 软件配置项 (*.winboxappitem)",
        )
        if not file_paths:
            return False

        import_summary = ImportSummary()
        failures = []
        for file_path in file_paths:
            try:
                item, transaction = self.share_package_manager.import_item_with_transaction(file_path)
                ensure_imported_positions(item, self.update_settings_manager)
                result = add_imported_software(item, transaction)
                if result == "replaced":
                    import_summary.replaced += 1
                    import_summary.add_resources(transaction.apply())
                elif result == "added":
                    import_summary.added += 1
                    import_summary.add_resources(transaction.apply())
                else:
                    import_summary.failed += 1
                    failures.append(f"{Path(file_path).name}: 下载项格式无效或无法合并。")
            except Exception as error:
                import_summary.failed += 1
                failures.append(f"{Path(file_path).name}: {error}")

        if failures:
            self._show_message(
                parent,
                "部分导入失败",
                f"{import_summary.format_message('下载项配置')}\n\n失败项：\n" + "\n".join(failures),
            )
            return import_summary.added + import_summary.replaced > 0

        self._show_message(
            parent,
            "导入完成",
            f"{import_summary.format_message('下载项配置')}\n\n"
            '相同目标资源内容不同会暂时覆盖；点击设置窗口“取消”会恢复旧资源。',
        )
        return True

    def _import_legacy_json(self, parent, file_path, local_items):
        """从旧版 JSON 文件导入软件配置列表（不包含资源文件）。"""
        try:
            data = json.loads(Path(file_path).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            self._show_message(parent, "导入失败", f"无法读取软件配置列表：{error}")
            return False, None

        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            self._show_message(parent, "导入失败", "导入文件不是有效的软件配置列表。")
            return False, None

        warning = (
            "导入旧 JSON 会按文件夹层级和名称合并当前软件配置列表。\n\n"
            "注意：旧 JSON 不包含脚本和图片文件。导入后如果资源缺失，需要手动把对应文件放回 WinBox 资源目录。\n\n"
            "确定继续导入吗？"
        )
        if not self._confirm(parent, "确认导入", warning):
            return False, None

        merged_items, summary = merge_software_item_trees(local_items, data.get("items", []))
        ensure_imported_positions(merged_items, self.update_settings_manager)
        import_result = {
            "items": merged_items,
            "resource_transaction": None,
            "summary": summary,
        }
        return True, import_result
