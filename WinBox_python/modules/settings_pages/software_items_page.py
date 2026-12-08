import unicodedata
from uuid import uuid4

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QTimer, Qt
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from ..app_settings import is_light_theme
from .folder_dialogs import ConfirmDialog, FolderEditDialog, MessageDialog
from .settings_widgets import (
    SETTINGS_PAGE_MARGINS,
    create_scale_control_row,
    create_settings_button,
    create_tree_action_button,
)
from .software_item_dialog import SoftwareItemDialog
from .dialog_lifetime import temporary_dialog
from ..config_manager import BASE_DIR
from ..dialog_theme import create_themed_menu
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar

ITEM_DATA_ROLE = Qt.UserRole
ITEM_TYPE_ROLE = Qt.UserRole + 1

MATERIAL_ICON_DIR = BASE_DIR / "images" / "material_icons"
APP_ICON_DIR = BASE_DIR / "images" / "icons"
FOLDER_ICON_PATH = MATERIAL_ICON_DIR / "folder.svg"
FOLDER_OPEN_ICON_PATH = MATERIAL_ICON_DIR / "folder-open.svg"
PYTHON_ICON_PATH = MATERIAL_ICON_DIR / "python.svg"
BAT_ICON_PATH = MATERIAL_ICON_DIR / "console.svg"
SOFTWARE_ICON_PATH = MATERIAL_ICON_DIR / "settings.svg"
ADD_FOLDER_ICON_PATH = APP_ICON_DIR / "cil-folder.png"
ADD_ITEM_ICON_PATH = APP_ICON_DIR / "cil-file.png"
DELETE_ICON_PATH = APP_ICON_DIR / "cil-x-circle.png"
IMPORT_ITEM_ICON_PATH = APP_ICON_DIR / "cil-data-transfer-down.png"


def _icon_from_path(icon_path):
    # QIcon/QPixmap 必须在 QApplication 创建之后才能安全创建。
    # 所以模块顶部只保存路径，真正创建按钮或树节点时再把路径转换成 QIcon。
    return QIcon(str(icon_path))


def build_software_items_page(window):
    # 软件配置列表页面只负责树状编辑体验；实际 JSON 读写由 SettingsWindow 统一协调。
    page = QFrame(window.pages)
    page.setObjectName("settingsPage")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(*SETTINGS_PAGE_MARGINS)
    layout.setSpacing(14)

    window.software_open_scripts_btn = create_settings_button("打开脚本文件夹", page, "toolbar")
    window.software_open_images_btn = create_settings_button("打开图片文件夹", page, "toolbar")
    window.software_export_btn = create_settings_button("导出软件列表", page, "toolbar")
    window.software_import_btn = create_settings_button("导入软件列表", page, "toolbar")
    window.software_help_btn = create_settings_button("帮助文档", page, "toolbar")
    window.software_open_scripts_btn.setToolTip("打开 user_scripts 文件夹。下载链接脚本、更新脚本、版本检测脚本都从这里选择。")
    window.software_open_images_btn.setToolTip("打开 images 文件夹。软件下载项和分类图标都从这里选择。")
    window.software_export_btn.setToolTip("导出当前软件配置列表分享包，包含树状配置、图标和脚本资源。")
    window.software_import_btn.setToolTip("按文件夹层级和名称合并软件配置列表：同一文件夹内同名软件更新，不同名称软件保留并追加；点击确定后才保存。")
    window.software_help_btn.setToolTip("脚本开发帮助文档 — 查看下载链接脚本、更新脚本的参数约定和输出格式（面向脚本开发者）")
    scale_controls = create_scale_control_row(
        page,
        window.scale_manager,
        "列表缩放",
        80,
        160,
        5,
        10,
        10,
        "%",
        "只调整软件配置树和后续软件下载列表的显示大小，不影响其他设置页面。推荐 100%。",
        "和左侧滑杆相同，用数字方式设置软件列表缩放百分比。",
    )
    window.software_tree_scale_slider = scale_controls["slider"]
    window.software_tree_scale_value_label = scale_controls["spin_box"]
    window.software_tree_scale_suffix_label = scale_controls["suffix_label"]
    layout.addLayout(scale_controls["layout"])

    window.software_add_folder_btn = create_tree_action_button(
        ADD_FOLDER_ICON_PATH,
        page,
        "新建分类文件夹。主窗口后续会按这些分类展示软件下载项。",
    )
    window.software_add_item_btn = create_tree_action_button(
        ADD_ITEM_ICON_PATH,
        page,
        "新建下载项。需要填写名称、获取下载链接脚本和更新方案。",
    )
    window.software_import_item_btn = create_tree_action_button(
        IMPORT_ITEM_ICON_PATH,
        page,
        "导入一个或多个软件配置项分享包（.winboxappitem）。在当前选中文件夹内同名软件会更新，不同名称软件会追加；资源可随设置取消恢复。",
    )
    window.software_delete_btn = create_tree_action_button(
        DELETE_ICON_PATH,
        page,
        "删除当前选中的文件夹或下载项。删除文件夹会同时删除里面的所有子项。",
    )
    if window.feature_policy.host_mode:
        # 主机模式只维护已有软件项的更新方案，不能从本机创建或导入新的下载项。
        window.software_add_item_btn.hide()
        window.software_import_item_btn.hide()
        window.software_open_scripts_btn.hide()
        window.software_help_btn.hide()

    tree_row = QHBoxLayout()
    tree_row.setContentsMargins(0, 0, 0, 0)
    tree_row.setSpacing(8)

    left_actions = QVBoxLayout()
    left_actions.setContentsMargins(0, 8, 0, 0)
    left_actions.setSpacing(8)
    left_actions.addWidget(window.software_open_scripts_btn)
    left_actions.addWidget(window.software_open_images_btn)
    left_actions.addWidget(window.software_export_btn)
    left_actions.addWidget(window.software_import_btn)
    left_actions.addWidget(window.software_help_btn)
    left_actions.addStretch()
    tree_row.addLayout(left_actions)

    window.software_tree = SoftwareItemsTree(window, page)
    tree_row.addWidget(window.software_tree, 1)

    tree_actions = QVBoxLayout()
    tree_actions.setContentsMargins(0, 8, 0, 0)
    tree_actions.setSpacing(8)
    tree_actions.addWidget(window.software_add_folder_btn)
    tree_actions.addWidget(window.software_add_item_btn)
    tree_actions.addWidget(window.software_import_item_btn)
    tree_actions.addWidget(window.software_delete_btn)
    tree_actions.addStretch()
    tree_row.addLayout(tree_actions)
    layout.addLayout(tree_row, 1)

    return page


class SoftwareItemsTree(QTreeWidget):
    # QTreeWidget 自带树状拖拽能力，dropEvent 后把变更标记为待保存即可。
    # 文件夹最多允许两层：一级分类、二级分类。
    # 主界面会用“一级 / 二级”的分类标题展示软件，所以这里从配置源头限制树的复杂度。
    MAX_FOLDER_DEPTH = 2

    def __init__(self, settings_window, parent=None):
        super().__init__(parent)
        self.settings_window = settings_window
        self.setObjectName("softwareItemsTree")
        self.setHeaderHidden(True)
        self.setIndentation(22)
        self.setAnimated(True)
        self.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, self))
        self.setHorizontalScrollBar(AutoHideScrollBar(Qt.Horizontal, self))
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_context_menu)
        self.itemDoubleClicked.connect(self._edit_double_clicked_item)
        self.itemExpanded.connect(self._update_folder_icon)
        self.itemCollapsed.connect(self._update_folder_icon)
        # 弹性回弹状态
        self._bounce_val = 0.0
        self._bounce_original_y = None
        self._bounce_anim = None
        self._bounce_timer = QTimer(self)
        self._bounce_timer.setSingleShot(True)
        self._bounce_timer.setInterval(150)
        self._bounce_timer.timeout.connect(self._bounce_back)

    def _edit_double_clicked_item(self, item, _column):
        """双击软件节点时打开现有编辑窗口。

        参数：item 是被双击的树节点；_column 是列号，当前树只显示一列。
        返回值：无。
        副作用：选中节点并打开 SoftwareItemDialog；文件夹双击仍保留 Qt 原生展开/折叠行为。
        调用限制：仅 type=software 节点可编辑，不能让文件夹误进入复杂软件下载项表单。
        """
        if not self._is_software(item):
            return
        self.setCurrentItem(item)
        self.edit_current()

    def _get_bounce(self):
        return self._bounce_val

    def _set_bounce(self, value):
        self._bounce_val = value
        vp = self.viewport()
        if self._bounce_original_y is None:
            self._bounce_original_y = vp.y()
        vp.move(vp.x(), self._bounce_original_y + int(value))

    _bounce = Property(float, _get_bounce, _set_bounce)

    def wheelEvent(self, event):
        vbar = self.verticalScrollBar()
        if not vbar or vbar.maximum() <= 0:
            super().wheelEvent(event)
            return

        delta = event.angleDelta().y()
        if delta == 0:
            return

        at_top = vbar.value() <= vbar.minimum()
        at_bottom = vbar.value() >= vbar.maximum()

        if (delta > 0 and at_top) or (delta < 0 and at_bottom):
            self._cancel_bounce()
            vp = self.viewport()
            if self._bounce_original_y is None:
                self._bounce_original_y = vp.y()
            sign = 1.0 if delta > 0 else -1.0
            overshoot = sign * (abs(delta) * 0.5 / (1.0 + abs(delta) * 0.00055))
            self._bounce_val += overshoot
            self._bounce_val = max(-300.0, min(300.0, self._bounce_val))
            vp.move(vp.x(), self._bounce_original_y + int(self._bounce_val))
            event.accept()
            self._bounce_timer.start()
            return

        if self._bounce_val != 0.0:
            self._instant_reset_bounce()
        super().wheelEvent(event)

    def _bounce_back(self):
        if self._bounce_val == 0.0:
            return
        self._cancel_bounce()
        vp = self.viewport()
        if not vp or self._bounce_original_y is None:
            self._clean_bounce()
            return
        anim = QPropertyAnimation(self, b"_bounce")
        anim.setDuration(300)
        anim.setStartValue(self._bounce_val)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(self._on_bounce_done)
        anim.start()
        self._bounce_anim = anim

    def _on_bounce_done(self):
        self._bounce_anim = None
        self._clean_bounce()

    def _clean_bounce(self):
        self._bounce_val = 0.0
        self._bounce_original_y = None

    def _instant_reset_bounce(self):
        self._cancel_bounce()
        vp = self.viewport()
        if vp and self._bounce_original_y is not None:
            vp.move(vp.x(), self._bounce_original_y)
        self._clean_bounce()

    def _cancel_bounce(self):
        if self._bounce_anim:
            self._bounce_anim.stop()
            self._bounce_anim.deleteLater()
            self._bounce_anim = None

    def dropEvent(self, event):
        super().dropEvent(event)
        self._normalize_tree()
        self.settings_window.software_items_dirty = True

    def load_items(self, items):
        """批量恢复软件树，构建期间暂停绘制，异常时也恢复原来的更新状态。"""
        updates_enabled = self.updatesEnabled()
        self.setUpdatesEnabled(False)
        try:
            self.clear()
            self.addTopLevelItems([self._item_from_node(node) for node in items])
            self.expandAll()
        finally:
            self.setUpdatesEnabled(updates_enabled)

    def export_items(self):
        return [self._node_from_item(self.topLevelItem(index)) for index in range(self.topLevelItemCount())]

    def add_folder(self, parent_item=None):
        target_parent = parent_item if self._is_folder(parent_item) else None
        if not self._can_add_child_folder(target_parent):
            self._show_depth_limit_message()
            return
        with temporary_dialog(FolderEditDialog("新建文件夹", parent=self)) as dialog:
            if dialog.exec() != FolderEditDialog.Accepted:
                return
            result = dialog.result_data
        node = {
            "type": "folder",
            "id": uuid4().hex,
            "name": result["name"],
            "icon": result.get("icon", ""),
            "children": [],
        }
        item = self._item_from_node(node)
        if target_parent:
            target_parent.addChild(item)
            target_parent.setExpanded(True)
        else:
            self.addTopLevelItem(item)
        self.setCurrentItem(item)
        self.settings_window.software_items_dirty = True

    def add_software(self, parent_item=None):
        if self.settings_window.feature_policy.host_mode:
            return
        target_parent = parent_item if self._is_folder(parent_item) else self.currentItem()
        if not self._is_folder(target_parent):
            target_parent = None
        with temporary_dialog(SoftwareItemDialog(self.settings_window.software_items_manager, parent=self)) as dialog:
            if dialog.exec() != SoftwareItemDialog.Accepted:
                return
            node = dialog.result_data
        item = self._item_from_node(node)
        if target_parent:
            target_parent.addChild(item)
            target_parent.setExpanded(True)
        else:
            self.addTopLevelItem(item)
        self.setCurrentItem(item)
        self.settings_window.software_items_dirty = True

    def add_imported_software(self, node, resource_transaction=None):
        """在当前父级按名称合并单项软件分享包，并登记资源回滚事务。

        参数：node 是包内软件配置；resource_transaction 是尚未应用的资源事务。
        返回值：新增返回 ``"added"``，替换返回 ``"replaced"``，无效或失败返回 False。
        副作用：可能暂时覆盖资源文件，并修改当前树；设置取消时由 SettingsWindow 回滚资源。
        调用限制：仅比较当前选中父文件夹内的同名软件，其他文件夹中的同名软件必须保留。
        """
        if not isinstance(node, dict) or node.get("type") != "software":
            return False
        target_parent = self._import_target_folder()
        imported_node = dict(node)
        try:
            if resource_transaction is not None:
                resource_transaction.apply()
            matches = self._matching_software_items(target_parent, imported_node.get("name", ""))
            if len(matches) == 1:
                item = matches[0]
                local_node = dict(item.data(0, ITEM_DATA_ROLE) or {})
                imported_node["id"] = local_node.get("id") or uuid4().hex
                item.setText(0, self._display_text(imported_node))
                item.setData(0, ITEM_DATA_ROLE, imported_node)
                item.setData(0, ITEM_TYPE_ROLE, "software")
                item.setIcon(0, self._icon_for_node(imported_node, expanded=False))
                result = "replaced"
            else:
                imported_node["id"] = uuid4().hex
                item = self._item_from_node(imported_node)
                if target_parent:
                    target_parent.addChild(item)
                    target_parent.setExpanded(True)
                else:
                    self.addTopLevelItem(item)
                result = "added"
            if resource_transaction is not None:
                self.settings_window._track_import_resource_transaction(resource_transaction)
        except Exception:
            if resource_transaction is not None:
                resource_transaction.rollback()
            return False
        self.setCurrentItem(item)
        self.settings_window.software_items_dirty = True
        return result

    def _matching_software_items(self, target_parent, name):
        """返回当前导入父级内待判断的同名软件项。"""
        normalized_name = unicodedata.normalize("NFKC", str(name or "")).strip().casefold()
        if not normalized_name:
            return []
        if target_parent:
            children = [target_parent.child(index) for index in range(target_parent.childCount())]
        else:
            children = [self.topLevelItem(index) for index in range(self.topLevelItemCount())]
        matches = []
        for child in children:
            if not self._is_software(child):
                continue
            node = child.data(0, ITEM_DATA_ROLE) or {}
            child_name = unicodedata.normalize("NFKC", str(node.get("name", "") or "")).strip().casefold()
            if child_name == normalized_name:
                matches.append(child)
        return matches

    def _import_target_folder(self):
        # 导入下载项时优先放进当前选中的文件夹。
        # 如果当前选中的是某个下载项，就放到它所在的父文件夹；没有选中项时放到根级。
        current = self.currentItem()
        if self._is_folder(current):
            return current
        if self._is_software(current) and self._is_folder(current.parent()):
            return current.parent()
        return None

    def edit_current(self):
        item = self.currentItem()
        if not self._is_software(item):
            return
        data = dict(item.data(0, ITEM_DATA_ROLE))
        with temporary_dialog(SoftwareItemDialog(
            self.settings_window.software_items_manager,
            data,
            self,
            host_mode=self.settings_window.feature_policy.host_mode,
        )) as dialog:
            if dialog.exec() != SoftwareItemDialog.Accepted:
                return
            node = dialog.result_data
        item.setText(0, self._display_text(node))
        item.setData(0, ITEM_DATA_ROLE, node)
        item.setData(0, ITEM_TYPE_ROLE, "software")
        item.setIcon(0, self._icon_for_node(node, expanded=False))
        self.settings_window.software_items_dirty = True

    def rename_folder(self, item=None):
        item = item or self.currentItem()
        if not self._is_folder(item):
            return
        data = dict(item.data(0, ITEM_DATA_ROLE))
        with temporary_dialog(FolderEditDialog("编辑文件夹", data, self)) as dialog:
            if dialog.exec() != FolderEditDialog.Accepted:
                return
            data.update(dialog.result_data)
        item.setText(0, data["name"])
        item.setIcon(0, self._icon_for_node(data, item.isExpanded()))
        item.setData(0, ITEM_DATA_ROLE, data)
        self.settings_window.software_items_dirty = True

    def delete_current(self):
        item = self.currentItem()
        if item is None:
            return
        if self._is_folder(item):
            message = "删除文件夹会同时删除里面的所有子文件夹和下载项，确定继续吗？"
        else:
            message = "确定删除这个下载项吗？"
        dialog = ConfirmDialog("确认删除", message, self)
        if dialog.exec() != ConfirmDialog.Accepted:
            return
        parent = item.parent()
        if parent:
            parent.removeChild(item)
        else:
            self.takeTopLevelItem(self.indexOfTopLevelItem(item))
        self.settings_window.software_items_dirty = True

    def _open_context_menu(self, position):
        item = self.itemAt(position)
        if item:
            self.setCurrentItem(item)
        else:
            # 树控件图标、文字和缩进之间有空隙；用户选中文件夹后在该行空白处右键时，
            # itemAt() 可能拿不到节点。这里用当前选中项兜底，避免文件夹右键菜单失效。
            item = self.currentItem()
        menu = create_themed_menu(
            self,
            is_light_theme(self.settings_window.theme_combo.currentText()),
        )
        if item is None:
            menu.addAction("新建文件夹", lambda: self.add_folder())
            if not self.settings_window.feature_policy.host_mode:
                menu.addAction("新建下载项", lambda: self.add_software())
        elif self._is_folder(item):
            add_folder_action = QAction("新建文件夹", menu)
            add_folder_action.triggered.connect(lambda: self.add_folder(item))
            add_folder_action.setEnabled(self._can_add_child_folder(item))
            menu.addAction(add_folder_action)
            if not self.settings_window.feature_policy.host_mode:
                menu.addAction("新建下载项", lambda: self.add_software(item))
            menu.addSeparator()
            menu.addAction("重命名文件夹", lambda: self.rename_folder(item))
            menu.addAction("修改文件夹图标", lambda: self.rename_folder(item))
            menu.addAction("删除文件夹", self.delete_current)
        else:
            menu.addAction("编辑", self.edit_current)
            menu.addAction("删除", self.delete_current)
            if not self.settings_window.feature_policy.host_mode:
                menu.addSeparator()
                data = dict(item.data(0, ITEM_DATA_ROLE) or {})
                menu.addAction("在资源管理器中显示获取脚本", lambda d=data: self.settings_window.show_software_script_in_explorer(d))
                menu.addAction("导出该下载项配置", lambda d=data: self.settings_window.export_single_software_item(d))
        menu.exec(self.viewport().mapToGlobal(position))

    def _item_from_node(self, node):
        item = QTreeWidgetItem()
        item.setText(0, self._display_text(node))
        # 子项由真正的树节点持有，不能在每层文件夹的数据里再次复制整棵子树。
        item.setData(0, ITEM_DATA_ROLE, {key: value for key, value in node.items() if key != "children"})
        item.setData(0, ITEM_TYPE_ROLE, node.get("type"))
        item.setIcon(0, self._icon_for_node(node, expanded=False))
        item.setFlags(item.flags() | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled)
        if node.get("type") == "software":
            item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled)
        for child in node.get("children", []):
            item.addChild(self._item_from_node(child))
        return item

    def _update_folder_icon(self, item):
        # 文件夹展开/折叠时切换图标，让树更像文件管理器的目录结构。
        if self._is_folder(item):
            data = dict(item.data(0, ITEM_DATA_ROLE) or {})
            item.setIcon(0, self._icon_for_node(data, item.isExpanded()))

    def _icon_for_node(self, node, expanded=False):
        # 文件夹和下载项都优先使用用户配置的图标。
        # 如果图标文件被移动或删除，就回退到默认类型图标，避免配置列表因为资源缺失崩溃。
        if node.get("type") == "folder":
            custom_icon = self._custom_icon(node)
            if custom_icon:
                return custom_icon
            return _icon_from_path(FOLDER_OPEN_ICON_PATH if expanded else FOLDER_ICON_PATH)
        custom_icon = self._custom_icon(node)
        if custom_icon:
            return custom_icon
        script_type = str(node.get("script_type", "")).lower()
        script_path = str(node.get("script", "")).lower()
        if script_type == "python" or script_path.endswith(".py"):
            return _icon_from_path(PYTHON_ICON_PATH)
        if script_type == "bat" or script_path.endswith(".bat"):
            return _icon_from_path(BAT_ICON_PATH)
        return _icon_from_path(SOFTWARE_ICON_PATH)

    def _custom_icon(self, node):
        # icon 字段可能是用户刚选的真实路径，也可能是保存后的 {APP_DIR} 可移植路径。
        # 这里复用配置管理器解析路径，找不到文件时返回 None，让调用方自然回退默认图标。
        icon_value = str(node.get("icon", "") or "").strip()
        if not icon_value:
            return None
        icon_path = self.settings_window.software_items_manager.resolve_path(icon_value)
        if not icon_path.exists() or not icon_path.is_file():
            return None
        return QIcon(str(icon_path))

    def _node_from_item(self, item):
        data = dict(item.data(0, ITEM_DATA_ROLE) or {})
        item_type = item.data(0, ITEM_TYPE_ROLE) or data.get("type")
        if item_type == "folder":
            data["type"] = "folder"
            data["name"] = item.text(0).strip() or data.get("name", "未命名文件夹")
            data["children"] = [self._node_from_item(item.child(index)) for index in range(item.childCount())]
            return data
        data["type"] = "software"
        data["name"] = self._software_name_from_display(item.text(0), data)
        return data

    def _normalize_tree(self):
        # 软件项不能作为父节点。拖拽后如果 Qt 把子项挂到了软件项下面，就把这些子项提升到同级。
        for item in self._walk_items():
            if not self._is_software(item) or item.childCount() == 0:
                continue
            parent = item.parent()
            insert_index = parent.indexOfChild(item) + 1 if parent else self.indexOfTopLevelItem(item) + 1
            while item.childCount():
                child = item.takeChild(0)
                if parent:
                    parent.insertChild(insert_index, child)
                else:
                    self.insertTopLevelItem(insert_index, child)
                insert_index += 1
        self._normalize_folder_depth()

    def _normalize_folder_depth(self):
        # 拖拽或旧数据导入可能产生超过两层的文件夹。
        # 为了不丢用户的软件项，这里把第三层及更深层级的内容提升到最近的二级文件夹下。
        changed = True
        while changed:
            changed = False
            for item in list(self._walk_items()):
                if not self._is_folder(item) or self._folder_depth(item) <= self.MAX_FOLDER_DEPTH:
                    continue
                parent = item.parent()
                if parent is None:
                    continue
                insert_index = parent.indexOfChild(item)
                while item.childCount():
                    child = item.takeChild(0)
                    parent.insertChild(insert_index, child)
                    insert_index += 1
                parent.removeChild(item)
                changed = True
                break

    def _walk_items(self):
        items = []
        for index in range(self.topLevelItemCount()):
            self._collect_item(self.topLevelItem(index), items)
        return items

    def _collect_item(self, item, items):
        items.append(item)
        for index in range(item.childCount()):
            self._collect_item(item.child(index), items)

    def _folder_depth(self, item):
        # 顶层文件夹深度为 1，顶层文件夹里的子文件夹深度为 2。
        depth = 0
        current = item
        while current is not None:
            if self._is_folder(current):
                depth += 1
            current = current.parent()
        return depth

    def _can_add_child_folder(self, parent_item):
        # parent_item 为 None 表示在根目录新建一级文件夹。
        # 一级文件夹下面可以新建二级文件夹；二级文件夹下面不能继续新建文件夹。
        if parent_item is None:
            return True
        return self._folder_depth(parent_item) < self.MAX_FOLDER_DEPTH

    def _show_depth_limit_message(self):
        dialog = MessageDialog("提示", "软件配置列表最多只能建立两层文件夹。二级文件夹下面可以添加下载项，但不能继续新建子文件夹。", self)
        dialog.exec()

    def _display_text(self, node):
        if node.get("type") == "software" and not node.get("enabled", True):
            return f"{node.get('name', '未命名下载项')}（已禁用）"
        return node.get("name", "未命名")

    def _software_name_from_display(self, text, data):
        if text.endswith("（已禁用）"):
            return text[:-5]
        return text or data.get("name", "未命名下载项")

    def _is_folder(self, item):
        return item is not None and item.data(0, ITEM_TYPE_ROLE) == "folder"

    def _is_software(self, item):
        return item is not None and item.data(0, ITEM_TYPE_ROLE) == "software"
