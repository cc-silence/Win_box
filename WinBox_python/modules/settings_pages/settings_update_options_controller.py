"""设置窗口更新选项控制器。

主要作用：集中管理“更新设置”页面里的包扫描扩展名和显示位置列表。
输入参数：window 是 SettingsWindow 实例，控制器通过它访问页面控件和
UpdateSettingsManager。返回值：各方法主要通过修改 window.update_settings_config
和页面控件产生效果。副作用：会刷新 QListWidget、显示提示文本、弹出右键菜单，
保存时会写入 update settings 配置文件。
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QTreeWidgetItem
from modules.app_settings import is_light_theme
from modules.dialog_theme import create_themed_menu


class SettingsUpdateOptionsController:
    """设置窗口更新选项控制器。

    输入参数：window 是 SettingsWindow 实例。
    副作用：会读写 window.update_settings_config，刷新更新设置页面控件，
    save_values() 会把更新设置写入配置文件。
    """

    def __init__(self, window):
        self._w = window

    def load_values(self):
        """把更新设置 JSON 回显到设置窗口。"""
        if not hasattr(self._w, "update_positions_list"):
            return
        config = self._w.update_settings_manager.normalize(self._w.update_settings_config)
        custom_ext = config["package_scan"].get("custom_extensions", [])
        self._w.update_custom_ext_input.setPlainText("\n".join(custom_ext))
        self._w.update_positions_list.blockSignals(True)
        self._w.update_positions_list.clear()
        default_id = config["display_positions"].get("default_id", "host")
        for item in config["display_positions"].get("items", []):
            label = item.get("name", "")
            if item.get("id") == default_id:
                label += "  [默认]"
            list_item = QTreeWidgetItem([label, ""])
            list_item.setData(0, Qt.UserRole, dict(item))
            list_item.setFlags(list_item.flags() | Qt.ItemIsEditable | Qt.ItemIsUserCheckable)
            list_item.setCheckState(1, Qt.Checked if item.get("show_in_host_mode", False) else Qt.Unchecked)
            list_item.setToolTip(1, "勾选后仅在主机模式显示；不勾选则仅在普通模式显示。")
            self._w.update_positions_list.addTopLevelItem(list_item)
        self._w.update_positions_list.blockSignals(False)

    def update_positions(self):
        """从 QListWidget 读取显示位置设置。"""
        items = []
        for row in range(self._w.update_positions_list.topLevelItemCount()):
            data = self._w.update_positions_list.topLevelItem(row).data(0, Qt.UserRole)
            if isinstance(data, dict):
                items.append(dict(data))
        default_id = self._w.update_settings_config.get("display_positions", {}).get("default_id", "host")
        ids = {item.get("id") for item in items}
        if default_id not in ids and items:
            default_id = items[0].get("id")
        self._w.update_settings_config = {
            "version": 2,
            "package_scan": {
                "custom_extensions": self._w.update_settings_manager.normalize_extensions(
                    self._w.update_custom_ext_input.toPlainText()
                ),
            },
            "display_positions": {"items": items, "default_id": default_id},
        }

    def add_position(self):
        """新增一个显示位置，并自动生成不重复的 id。"""
        name = self._w.update_position_name_input.text().strip()
        if not name:
            self._show_message("请先填写显示位置名称。")
            return
        self.update_positions()
        items = self._w.update_settings_config["display_positions"]["items"]
        item_id = self._w.update_settings_manager.safe_position_id(name)
        used = {item["id"] for item in items}
        base_id = item_id
        index = 2
        while item_id in used:
            item_id = f"{base_id}_{index}"
            index += 1
        items.append({"id": item_id, "name": name, "enabled": True, "show_in_host_mode": False})
        self.load_values()
        self._w.update_position_name_input.clear()

    def rename_position(self):
        """进入当前显示位置的重命名状态。"""
        current = self._w.update_positions_list.currentItem()
        if current is None:
            self._show_message("请选择要重命名的显示位置。")
            return
        self._w.update_positions_list.editItem(current)

    def delete_position(self):
        """删除当前显示位置，至少保留一个位置。"""
        current = self._w.update_positions_list.currentItem()
        if current is None:
            self._show_message("请选择要删除的显示位置。")
            return
        if self._w.update_positions_list.topLevelItemCount() <= 1:
            self._show_message("至少需要保留一个显示位置。")
            return
        row = self._w.update_positions_list.indexOfTopLevelItem(current)
        self._w.update_positions_list.takeTopLevelItem(row)
        self.update_positions()
        self.load_values()

    def set_default_position(self):
        """把当前显示位置设为默认。"""
        current = self._w.update_positions_list.currentItem()
        if current is None:
            self._show_message("请选择默认显示位置。")
            return
        data = current.data(0, Qt.UserRole)
        if isinstance(data, dict):
            self.update_positions()
            self._w.update_settings_config["display_positions"]["default_id"] = data.get("id", "host")
            self.load_values()

    def on_item_changed(self, item, column=0):
        """处理显示位置重命名和主机模式专用勾选。"""
        data = item.data(0, Qt.UserRole)
        if not isinstance(data, dict):
            return
        if column == 1:
            data["show_in_host_mode"] = item.checkState(1) == Qt.Checked
            item.setData(0, Qt.UserRole, data)
            self.update_positions()
            return
        if column != 0:
            return
        text = item.text(0).replace("  [默认]", "").strip()
        if not text:
            self._show_message("显示位置名称不能为空。")
            self.load_values()
            return
        # 只改显示名，不改 id，避免下载项里保存的引用丢失。
        data["name"] = text
        item.setData(0, Qt.UserRole, data)
        self.update_positions()

    def show_menu(self, pos):
        """显示显示位置列表的右键菜单。"""
        item = self._w.update_positions_list.itemAt(pos)
        if item is None:
            return
        self._w.update_positions_list.setCurrentItem(item)
        menu = create_themed_menu(
            self._w,
            is_light_theme(self._w.theme_combo.currentText()),
        )
        rename_action = QAction("重命名", menu)
        delete_action = QAction("删除", menu)
        default_action = QAction("设为默认", menu)
        rename_action.triggered.connect(self.rename_position)
        delete_action.triggered.connect(self.delete_position)
        default_action.triggered.connect(self.set_default_position)
        menu.addAction(rename_action)
        menu.addAction(delete_action)
        menu.addSeparator()
        menu.addAction(default_action)
        menu.exec(self._w.update_positions_list.viewport().mapToGlobal(pos))

    def save_values(self, persist=True):
        """同步页面状态，并按需将更新设置配置写入磁盘。"""
        if not hasattr(self._w, "update_positions_list"):
            return
        self.update_positions()
        if persist:
            self._w.update_settings_manager.save(self._w.update_settings_config)

    def _show_message(self, text):
        """显示更新设置页内提示文本。"""
        self._w.update_position_message.setText(text)
        self._w.update_position_message.show()
