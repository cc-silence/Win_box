"""常用命令列表设置页，复用常用设置的网格和列表工作区。"""

import copy

from PySide6.QtCore import Qt

from modules.command_services.command_resource_service import COMMAND_SCRIPT_DIR, CommandResourceService
from modules.config_services.command_items_manager import CommandItem, CommandItemsManager
from modules.common_widgets.common_dialogs import ConfirmDialog
from modules.dialog_theme import create_themed_menu, detect_light_theme
from modules.settings_pages.command_item_dialog import CommandItemDialog
from modules.settings_pages.dialog_lifetime import temporary_dialog
from modules.settings_pages.launcher_list_workspace import build_launcher_list_workspace
from modules.settings_pages.quick_settings_page import QuickSettingsGridWidget
from modules.settings_pages.quick_settings_separator_dialog import QuickSettingsSeparatorDialog


def build_command_items_page(window, parent=None):
    """创建设置窗口中的常用命令列表页面。

    参数：window 是 SettingsWindow，提供目录、预设和提示服务；parent 是承载本子页的堆栈。
    返回值：复用启动器列表工作区构建的设置页。
    副作用：创建命令列表网格和按钮并挂到 window，不保存配置。
    调用限制：主界面命令窗口尚未实现，本页只负责配置管理。
    """
    # 设置窗口可能已在延迟页面创建前建立管理器，避免分享服务和网格各持有不同实例。
    if not hasattr(window, "_command_items_manager"):
        window._command_items_manager = CommandItemsManager()
    action_specs = (
        ("scripts", "打开脚本文件夹", "打开 user_scripts\\command 文件夹；BAT 和 HTA 命令脚本放在这里。", lambda: window._open_local_folder(CommandResourceService.ensure_command_script_dir())),
        ("images", "打开图片文件夹", "打开 images 文件夹，命令按钮图标从这里选择。", window._open_images_dir),
        ("export", "导出预设", "导出当前常用命令列表、分组、备注和相关资源。", window._export_command_items),
        ("import", "导入预设", "按名称合并常用命令列表：同名项目更新，不同名称项目保留并追加；相同目标资源按内容判断是否覆盖。", window._import_command_items),
        ("import_item", "导入单个预设", "导入一个常用命令预设：同名项目更新，不同名称项目追加到当前列表末尾。", window._import_command_item),
        ("separator", "添加分隔符", "添加可自定义名称的横向分隔符，用于给命令分组。", lambda: _add_command_separator(window)),
    )
    page, grid, _buttons = build_launcher_list_workspace(
        parent or window.pages,
        "",
        action_specs,
        lambda parent: QuickSettingsGridWidget(parent, metrics={
            "width": 100,
            "height": 100,
            "icon_size": 40,
            "label_height": 34,
        }),
    )
    window._command_items_grid = grid
    _load_command_items_data(window)
    grid.add_requested.connect(lambda separator_id: _add_command_item(window, separator_id))
    grid.item_double_clicked.connect(lambda item_id: _edit_command_item(window, item_id))
    grid.context_requested.connect(lambda item_id, pos: _show_command_context_menu(window, item_id, pos))
    grid.items_reordered.connect(lambda ids: _reorder_command_items(window, ids))
    return page


def restore_command_items(window, snapshot):
    """恢复打开设置前的命令列表配置，用于外层取消操作。"""
    window._command_items_manager.save(copy.deepcopy(snapshot))
    if hasattr(window, "_command_items_grid"):
        _load_command_items_data(window)


def _load_command_items_data(window):
    """从命令配置管理器读取条目并刷新共享网格。"""
    window._command_items_grid.set_items(window._command_items_manager.get_items())


def _add_command_item(window, separator_id=None):
    """打开命令编辑弹窗，保存后追加到指定分组。"""
    with temporary_dialog(CommandItemDialog(window)) as dialog:
        dialog.saved.connect(lambda item: _on_command_item_added(window, item, separator_id))
        dialog.exec()


def _on_command_item_added(window, item, separator_id):
    """把新命令按分组末尾规则写入配置并刷新网格。"""
    window._command_items_manager.add_item_after_separator(item, separator_id)
    _load_command_items_data(window)


def _add_command_separator(window):
    """创建命令列表分隔符，空名称代表纯横线。"""
    with temporary_dialog(QuickSettingsSeparatorDialog(window)) as dialog:
        dialog.saved.connect(lambda name: _on_command_separator_added(window, name))
        dialog.exec()


def _on_command_separator_added(window, name):
    """写入分隔符并刷新网格。"""
    window._command_items_manager.add_item(
        CommandItem(name=name, command_mode="separator", command_text="", entry_type="separator")
    )
    _load_command_items_data(window)


def _edit_command_item(window, item_id):
    """编辑命令或分隔符，并将结果写回命令配置。"""
    item = next((entry for entry in window._command_items_manager.get_items() if entry.id == item_id), None)
    if item is None:
        return
    if item.is_separator:
        with temporary_dialog(QuickSettingsSeparatorDialog(window, item.name)) as dialog:
            dialog.saved.connect(lambda name: _update_command_separator(window, item, name))
            dialog.exec()
        return
    with temporary_dialog(CommandItemDialog(window, item)) as dialog:
        dialog.saved.connect(lambda updated: _update_command_item(window, updated))
        dialog.exec()


def _update_command_item(window, item):
    """保存编辑后的命令条目并刷新网格。"""
    window._command_items_manager.update_item(item)
    _load_command_items_data(window)


def _update_command_separator(window, item, name):
    """保存分隔符名称；空名称保持纯横线行为。"""
    item.name = name
    window._command_items_manager.update_item(item)
    _load_command_items_data(window)


def _delete_command_item(window, item_id):
    """确认后删除选中的命令或分隔符。"""
    item = next((entry for entry in window._command_items_manager.get_items() if entry.id == item_id), None)
    if item is None:
        return
    message = "确定要删除这个命令分隔符吗？" if item.is_separator else "确定要删除这个常用命令吗？"
    with temporary_dialog(ConfirmDialog("确认删除", message, window)) as dialog:
        if dialog.exec() == ConfirmDialog.Accepted:
            window._command_items_manager.delete_item(item_id)
            _load_command_items_data(window)


def _reorder_command_items(window, ordered_ids):
    """保存共享网格拖拽产生的命令顺序。"""
    window._command_items_manager.reorder_items(list(ordered_ids))
    _load_command_items_data(window)


def _move_command_item(window, item_id, direction):
    """按上下移动操作重排命令条目。"""
    items = window._command_items_manager.get_items()
    ids = [item.id for item in items]
    if item_id not in ids:
        return
    index = ids.index(item_id)
    target = index + direction
    if target < 0 or target >= len(ids):
        return
    ids[index], ids[target] = ids[target], ids[index]
    _reorder_command_items(window, ids)


def _show_command_context_menu(window, item_id, global_pos):
    """显示与常用设置一致的命令条目右键菜单。"""
    item = next((entry for entry in window._command_items_manager.get_items() if entry.id == item_id), None)
    if item is None:
        return
    with temporary_dialog(create_themed_menu(window, detect_light_theme(window))) as menu:
        edit_action = menu.addAction("重命名" if item.is_separator else "编辑")
        delete_action = menu.addAction("删除")
        export_action = None
        if not item.is_separator:
            menu.addSeparator()
            export_action = menu.addAction("导出该常用命令预设")
        menu.addSeparator()
        up_action = menu.addAction("上移")
        down_action = menu.addAction("下移")
        action = menu.exec(global_pos)
        if action == edit_action:
            _edit_command_item(window, item_id)
        elif action == delete_action:
            _delete_command_item(window, item_id)
        elif export_action is not None and action == export_action:
            window._export_command_item(item.to_dict())
        elif action == up_action:
            _move_command_item(window, item_id, -1)
        elif action == down_action:
            _move_command_item(window, item_id, 1)
