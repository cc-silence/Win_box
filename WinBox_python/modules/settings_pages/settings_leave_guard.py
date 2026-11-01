"""用户配置的未保存离开拦截，不干扰软件设置自动保存。"""
from contextlib import contextmanager

from PySide6.QtCore import QEvent, QObject
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog

class UserSettingsLeaveGuard(QObject):
    """比较现有编辑基线，离开时要求保存或取消离开；不轮询不写配置。"""
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._depth = 0
        self._asking = False
        window.installEventFilter(self)

    @contextmanager
    def suspended(self):
        """显式取消恢复时暂停拦截，避免恢复中间状态再次提问。"""
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1

    def has_pending(self):
        """仅检查用户配置域；数据没变时不弹窗，不加载隐藏页面。"""
        w = self.window
        baseline = getattr(w, "_edit_snapshot", None)
        if not baseline:
            return False
        items = w.software_tree.export_items() if hasattr(w, "software_tree") else w.software_items_config.get("items", [])
        if items != baseline["software_items"]:
            return True
        scale = w.software_items_manager.clamp_ui_scale(
            w.software_tree_scale_slider.value() if hasattr(w, "software_tree_scale_slider") else w.software_items_config.get("ui_scale", 100)
        )
        if scale != w.software_items_manager.clamp_ui_scale(baseline["software_items_config"].get("ui_scale", 100)):
            return True
        w._update_options_ctrl.save_values(persist=False)
        current_update = {key: value for key, value in w.update_settings_config.items() if key != "version"}
        original_update = {key: value for key, value in baseline["update_settings_config"].items() if key != "version"}
        if current_update != original_update:
            return True
        for name, key in (("_quick_settings_manager", "quick_settings_config"),
                          ("_command_items_manager", "command_items_config"),
                          ("_shortcut_files_manager", "shortcut_files_config")):
            manager = getattr(w, name)
            if manager.is_dirty() and manager.load() != baseline[key]:
                return True
        return bool(w._import_resource_transactions)

    def confirm(self):
        """弹窗保存成功才返回 True；取消或校验失败均保留原页。"""
        if self._depth:
            return True
        if self._asking:
            return False
        if not self.has_pending():
            return True
        self._asking = True
        w = self.window
        try:
            parent = w.window_frame.window() if getattr(w, "_embedded_page", False) else w
            dialog = ConfirmDialog(
                "更改尚未保存",
                "用户配置的更改尚未保存。是否保存后继续离开？\n选择取消会留在当前页面，保留正在编辑的内容。",
                parent, yes_text="保存", no_text="取消",
            )
            if dialog.exec() != ConfirmDialog.Accepted:
                return False
            try:
                return w._accept_settings(finish=False) is True
            except (OSError, ValueError) as error:
                MessageDialog("无法保存设置", str(error), parent).exec()
                return False
        finally:
            self._asking = False

    def discard(self):
        """保留原来“取消”按钮的撤销行为，恢复期间不重复拦截。"""
        with self.suspended():
            self.window._reject_other_settings()

    def close_requested(self):
        """标题栏关闭与 Esc 先询问，不把关闭当成显式丢弃。"""
        if self.confirm():
            self.window.reject()

    def eventFilter(self, watched, event):
        if watched is self.window and event.type() == QEvent.Close and not self.confirm():
            event.ignore()
            return True
        return super().eventFilter(watched, event)

def confirm_main_window_leave(window):
    """主窗口导航和退出共用的轻量入口，不创建设置页。"""
    settings = getattr(window, "settings_window", None)
    guard = getattr(settings, "_user_changes", None)
    return guard is None or guard.confirm()
