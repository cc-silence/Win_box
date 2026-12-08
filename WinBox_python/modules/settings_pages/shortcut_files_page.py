"""快捷命令设置中的常用文件列表子页。"""

from itertools import islice
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFileDialog

from modules.common_widgets.grouped_launcher_grid import GroupedLauncherGrid, launcher_tile_metrics
from modules.config_services.shortcut_files_manager import ShortcutFileItem, ShortcutFilesManager
from modules.dialog_theme import create_themed_menu, detect_light_theme
from modules.platform_services.file_icon_provider import FileIconProvider
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog
from modules.settings_pages.dialog_lifetime import temporary_dialog
from modules.settings_pages.folder_dialogs import TextInputDialog
from modules.settings_pages.launcher_list_workspace import build_launcher_list_workspace
from modules.settings_pages.shortcut_file_dialog import ShortcutFileDialog
from modules.shortcut_files.shortcut_file_resource_service import ShortcutFileResourceService


def build_shortcut_files_page(window, parent):
    """创建常用文件列表子页。

    参数：window 是 SettingsWindow；parent 是“快捷命令”内部堆栈。
    返回值：创建好的设置页 QWidget。
    副作用：创建并挂载文件配置管理器和分组网格；用户操作会通过管理器写配置。
    调用限制：页面只管理文件展示配置，打开文件由快捷弹窗执行器负责。
    """

    # 设置窗口可能已在延迟页面创建前建立管理器，保证取消和分享使用相同配置实例。
    if not hasattr(window, "_shortcut_files_manager"):
        window._shortcut_files_manager = ShortcutFilesManager()
    window._shortcut_file_icon_provider = FileIconProvider()
    action_specs = (
        ("back", "返回上级", "返回常用文件根网格。", lambda: _open_group(window, "")),
        ("add_file", "添加文件", "选择一个或多个文件，WinBox 只保存快捷打开路径。", lambda: _choose_files(window)),
        ("add_folder", "添加文件夹", "选择文件夹加入当前网格或当前打开的分组。", lambda: _choose_folder(window)),
        ("images", "打开图片文件夹", "打开 images 文件夹；自定义显示图标必须位于该目录。", window._open_images_dir),
        ("export", "导出预设", "导出常用文件配置、分组、备注和自定义图片图标；不会复制目标文件或文件夹。", window._export_shortcut_files),
        ("import", "导入预设", "导入常用文件配置和自定义图片图标，会替换当前常用文件列表。", window._import_shortcut_files),
    )
    page, grid, buttons = build_launcher_list_workspace(
        parent,
        "",
        action_specs,
        lambda parent: GroupedLauncherGrid(
            parent,
            open_group_on_click=True,
            tile_metrics=launcher_tile_metrics(100, 100, 40, 34),
        ),
    )
    window._shortcut_files_grid = grid
    window._shortcut_files_buttons = buttons
    window._shortcut_files_open_group_id = ""
    buttons["back"].hide()
    grid.item_double_clicked.connect(lambda item_id: _edit_item(window, item_id))
    grid.group_opened.connect(lambda group_id: _open_group(window, group_id))
    grid.item_context_requested.connect(lambda item_id, pos: _show_item_menu(window, item_id, pos))
    grid.group_context_requested.connect(lambda group_id, pos: _show_group_menu(window, group_id, pos))
    grid.merge_requested.connect(lambda source_id, target_id: _merge_items(window, source_id, target_id))
    grid.move_requested.connect(lambda item_id, group_id: _move_item(window, item_id, group_id))
    grid.external_paths_dropped.connect(lambda paths, target_id: _add_external_paths(window, paths, target_id))
    _refresh_grid(window)
    return page


def restore_shortcut_files(window, snapshot):
    """恢复设置窗口打开时的常用文件配置快照。"""
    window._shortcut_files_manager.save(snapshot)
    window._shortcut_files_open_group_id = ""
    if hasattr(window, "_shortcut_files_grid"):
        _refresh_grid(window)


def _choose_files(window):
    """通过文件选择器批量添加文件到当前根网格或打开分组。"""
    paths, _ = QFileDialog.getOpenFileNames(window, "添加常用文件", str(Path.home()), "所有文件 (*.*)")
    _add_external_paths(window, paths, "")


def _choose_folder(window):
    """通过文件夹选择器添加一个文件夹到当前根网格或打开分组。"""
    path = QFileDialog.getExistingDirectory(window, "添加常用文件夹", str(Path.home()))
    if path:
        _add_external_paths(window, [path], "")


def _add_external_paths(window, paths, target_id):
    """新增资源管理器或选择器提供的路径，并按落点决定根网格、分组或新建分组。"""
    manager = window._shortcut_files_manager
    items = manager.get_items()
    groups = manager.get_groups()
    target_parent_group = next((group.id for group in groups.values() if target_id in group.item_ids), "")
    if target_parent_group:
        target_id = ""
        window._shortcut_files_open_group_id = target_parent_group
    if target_id in items:
        _add_paths_onto_item(window, paths, target_id)
        return
    existing = {str(item.resolve_target_path()).lower() for item in items.values()}
    destination_group = window._shortcut_files_open_group_id or (target_id if target_id in groups else "")
    valid_items = []
    errors = []
    for raw_path in paths:
        try:
            portable_path, target_type = ShortcutFileResourceService.prepare_target_path(raw_path)
            resolved = str(Path(raw_path).resolve()).lower()
            if resolved in existing:
                continue
            valid_items.append(ShortcutFileItem(
                ShortcutFileResourceService.suggested_name(raw_path), target_type, portable_path,
            ))
            existing.add(resolved)
        except ValueError as error:
            errors.append(str(error))
    for item in valid_items:
        manager.add_item(item, destination_group)
    if errors:
        with temporary_dialog(MessageDialog("部分资源未添加", "\n".join(errors[:3]), window)) as dialog:
            dialog.exec()
    _refresh_grid(window)


def _add_paths_onto_item(window, paths, target_id):
    """把外部路径落到普通项目时建立分组并加入全部有效的新项目。"""
    manager = window._shortcut_files_manager
    items = manager.get_items()
    target = items.get(target_id)
    if target is None:
        return
    existing = {str(item.resolve_target_path()).lower() for item in items.values()}
    new_items = []
    for raw_path in paths:
        try:
            portable_path, target_type = ShortcutFileResourceService.prepare_target_path(raw_path)
            resolved = str(Path(raw_path).resolve()).lower()
            if resolved not in existing:
                new_items.append(ShortcutFileItem(ShortcutFileResourceService.suggested_name(raw_path), target_type, portable_path))
                existing.add(resolved)
        except ValueError:
            continue
    if not new_items:
        return
    first = new_items.pop(0)
    manager.add_item(first)
    group = manager.create_group_from_items(target_id, first.id, target.name)
    for item in new_items:
        manager.add_item(item, group.id)
    _refresh_grid(window)


def _merge_items(window, source_id, target_id):
    """内部项目覆盖时建立分组；已在分组内的项目只能拖入已有分组。"""
    if window._shortcut_files_open_group_id:
        # 当前视口已经是一个分组，覆盖卡片只表示调整组内位置，不能建立嵌套分组。
        _move_item(window, source_id, window._shortcut_files_open_group_id)
        return
    try:
        window._shortcut_files_manager.create_group_from_items(source_id, target_id)
    except ValueError as error:
        with temporary_dialog(MessageDialog("无法建立分组", str(error), window)) as dialog:
            dialog.exec()
        return
    _refresh_grid(window)


def _move_item(window, item_id, group_id):
    """把项目移入分组，或在根网格空白处移回根网格。"""
    try:
        window._shortcut_files_manager.move_item(item_id, group_id or None)
    except ValueError as error:
        with temporary_dialog(MessageDialog("无法移动项目", str(error), window)) as dialog:
            dialog.exec()
        return
    _refresh_grid(window)


def _open_group(window, group_id):
    """切换根网格或指定分组的内部项目视图。"""
    window._shortcut_files_open_group_id = group_id
    window._shortcut_files_buttons["back"].setVisible(bool(group_id))
    _refresh_grid(window)


def _edit_item(window, item_id):
    """打开项目编辑弹窗，保存后更新显示元数据。"""
    item = window._shortcut_files_manager.get_items().get(item_id)
    if item is None:
        return
    with temporary_dialog(ShortcutFileDialog(item.target_type, item, window)) as dialog:
        dialog.saved.connect(lambda updated: _save_item(window, updated))
        dialog.exec()


def _save_item(window, item):
    """写入编辑后的项目并刷新当前网格。"""
    window._shortcut_files_manager.update_item(item)
    _refresh_grid(window)


def _show_item_menu(window, item_id, global_pos):
    """显示普通项目的编辑、删除和移出分组菜单。"""
    with temporary_dialog(create_themed_menu(window, detect_light_theme(window))) as menu:
        edit_action = menu.addAction("编辑")
        delete_action = menu.addAction("删除")
        root_action = None
        if window._shortcut_files_open_group_id:
            menu.addSeparator()
            root_action = menu.addAction("移到根网格")
        action = menu.exec(global_pos)
        if action == edit_action:
            _edit_item(window, item_id)
        elif action == delete_action:
            with temporary_dialog(ConfirmDialog("确认删除", "删除后只会移除 WinBox 中的常用文件项目，不会删除原始文件或文件夹。", window)) as dialog:
                if dialog.exec() == ConfirmDialog.Accepted:
                    window._shortcut_files_manager.delete_item(item_id)
                    _refresh_grid(window)
        elif root_action is not None and action == root_action:
            _move_item(window, item_id, "")


def _show_group_menu(window, group_id, global_pos):
    """显示分组的打开、重命名和解散操作。"""
    group = window._shortcut_files_manager.get_groups().get(group_id)
    if group is None:
        return
    with temporary_dialog(create_themed_menu(window, detect_light_theme(window))) as menu:
        open_action = menu.addAction("打开分组")
        rename_action = menu.addAction("重命名分组")
        dissolve_action = menu.addAction("解散分组")
        action = menu.exec(global_pos)
        if action == open_action:
            _open_group(window, group_id)
        elif action == rename_action:
            with temporary_dialog(TextInputDialog("重命名分组", "分组名称只在 WinBox 中显示。", window, default=group.name)) as dialog:
                if dialog.exec() == TextInputDialog.Accepted:
                    window._shortcut_files_manager.rename_group(group_id, dialog.result_text)
                    _refresh_grid(window)
        elif action == dissolve_action:
            window._shortcut_files_manager.dissolve_group(group_id)
            _refresh_grid(window)


def _refresh_grid(window):
    """根据当前根网格或分组构造节点字典，并请求公共网格重绘。"""
    manager = window._shortcut_files_manager
    config = manager.load()
    items = manager.get_items(config)
    groups = manager.get_groups(config)
    parent_group_id = window._shortcut_files_open_group_id
    order = groups[parent_group_id].item_ids if parent_group_id in groups else config["root_order"]
    nodes = []
    for node_id in order:
        if not parent_group_id and node_id in groups:
            group = groups[node_id]
            valid_ids = (item_id for item_id in group.item_ids if item_id in items)
            icons = [_item_icon(window, items[item_id]) for item_id in islice(valid_ids, 4)]
            nodes.append({"id": group.id, "kind": "group", "name": group.name, "preview_icons": icons, "tooltip": f"{group.name}\n包含 {len(group.item_ids)} 个项目"})
        elif node_id in items:
            item = items[node_id]
            target = item.resolve_target_path()
            exists = target.exists() and ((item.target_type == "folder" and target.is_dir()) or (item.target_type == "file" and target.is_file()))
            tooltip = item.name + (f"\n{item.notes}" if item.notes else "") + f"\n{target}"
            if not exists:
                tooltip += "\n目标资源不可用：请检查是否被移动、删除或无权限访问。"
            nodes.append({"id": item.id, "kind": "item", "name": item.name, "icon": _item_icon(window, item), "tooltip": tooltip})
    window._shortcut_files_grid.set_nodes(nodes)


def _item_icon(window, item):
    """返回项目显示图标：自定义图片优先，其次是 Windows 文件或 EXE 原生图标。"""
    custom_icon = item.resolve_icon_path()
    if item.icon_path and custom_icon.is_file():
        return QIcon(str(custom_icon))
    return window._shortcut_file_icon_provider.icon_for_path(item.resolve_target_path())
