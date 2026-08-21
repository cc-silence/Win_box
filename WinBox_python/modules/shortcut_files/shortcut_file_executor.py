"""常用文件的安全打开服务。"""

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices


class ShortcutFileExecutor:
    """打开常用文件或文件夹，不创建对话框、不修改资源。

    调用方传入已经保存的 ShortcutFileItem；返回 (success, message)，失败信息由 UI 以统一
    主题弹窗展示。目标每次执行前重新校验，防止用户移动或删除资源后程序崩溃。
    """

    @staticmethod
    def open_item(item):
        """使用系统关联程序打开文件或文件夹。"""
        target = item.resolve_target_path()
        if not target.exists():
            return False, f"目标资源不存在：{target}。请检查文件是否被移动、删除，或重新编辑常用文件项目。"
        if item.target_type == "folder" and not target.is_dir():
            return False, f"目标不再是文件夹：{target}。请重新选择正确的文件夹。"
        if item.target_type == "file" and not target.is_file():
            return False, f"目标不再是文件：{target}。请重新选择正确的文件。"
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            return False, f"Windows 无法打开目标资源：{target}。请检查文件关联、权限或路径是否有效。"
        return True, ""
