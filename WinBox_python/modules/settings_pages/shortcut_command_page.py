"""“快捷命令”设置分类的二级堆栈外壳。"""

from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from modules.settings_pages.command_items_page import build_command_items_page
from modules.settings_pages.settings_widgets import create_settings_navigation_tab


class ShortcutSettingsPages(QStackedWidget):
    """首次进入常用文件时才创建其网格，避免命令页连带读取文件图标。

    参数：window 提供设置业务状态，parent 为当前分类外壳。
    副作用：按需创建一次文件页面，不写配置、不执行文件或命令。
    """

    def __init__(self, window, parent):
        super().__init__(parent)
        self._settings_window = window
        self._files_created = False
        self.addWidget(build_command_items_page(window, self))
        self.addWidget(QWidget(self))

    def setCurrentIndex(self, index):
        """先准备目标子页，再切换；再次进入复用原网格及组内位置。"""
        if index == 1 and not self._files_created:
            from modules.settings_pages.shortcut_files_page import build_shortcut_files_page
            placeholder = self.widget(1)
            page = build_shortcut_files_page(self._settings_window, self)
            self.removeWidget(placeholder)
            placeholder.deleteLater()
            self.insertWidget(1, page)
            self._files_created = True
        super().setCurrentIndex(index)


def build_shortcut_command_page(window):
    """创建“常用命令列表 / 常用文件列表”二级设置页。

    参数：window 是 SettingsWindow，提供配置、主题、导入导出和提示服务。
    返回值：包含切换按钮和内部 QStackedWidget 的页面。
    副作用：先创建命令子页，文件子页首次点击时创建；不直接保存配置。
    调用限制：命令和文件数据域分别由各自管理器负责，外壳不混入 CRUD 逻辑。
    """

    page = QFrame(window.pages)
    page.setObjectName("shortcutCommandSettingsPage")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    switcher = QFrame(page)
    switcher.setObjectName("settingsSubpageNavigation")
    switcher_layout = QHBoxLayout(switcher)
    switcher_layout.setContentsMargins(0, 0, 0, 0)
    switcher_layout.setSpacing(6)
    command_button = create_settings_navigation_tab(
        "常用命令列表", switcher, "切换到快捷弹窗中的常用命令列表管理页。",
    )
    file_button = create_settings_navigation_tab(
        "常用文件列表", switcher, "切换到快捷弹窗中的常用文件、文件夹和分组管理页。",
    )
    # 标签宽度由公共控件按文字、状态点和主题内边距测量，右侧保留弹性空白。
    group = QButtonGroup(page)
    group.setExclusive(True)
    group.addButton(command_button, 0)
    group.addButton(file_button, 1)
    switcher_layout.addWidget(command_button)
    switcher_layout.addWidget(file_button)
    switcher_layout.addStretch(1)
    stack = ShortcutSettingsPages(window, page)
    stack.setObjectName("shortcutCommandPageStack")
    layout.addWidget(switcher, 0)
    layout.addWidget(stack, 1)
    command_button.setChecked(True)
    group.idClicked.connect(stack.setCurrentIndex)
    window._shortcut_command_stack = stack
    window._shortcut_command_buttons = (command_button, file_button)
    return page
