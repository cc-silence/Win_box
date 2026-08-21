"""“快捷命令”设置分类的二级堆栈外壳。"""

from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QStackedWidget, QVBoxLayout

from modules.settings_pages.command_items_page import build_command_items_page
from modules.settings_pages.settings_widgets import create_settings_navigation_tab
from modules.settings_pages.shortcut_files_page import build_shortcut_files_page


def build_shortcut_command_page(window):
    """创建“常用命令列表 / 常用文件列表”二级设置页。

    参数：window 是 SettingsWindow，提供配置、主题、导入导出和提示服务。
    返回值：包含切换按钮和内部 QStackedWidget 的页面。
    副作用：创建两个子页面并在 window 上保存其业务控件引用；不直接保存配置。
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
    # 二级页面入口按内容区固定宽度排列，右侧留白明确表示导航而非操作按钮。
    button_width = window.scale_manager.px(144)
    command_button.setFixedWidth(button_width)
    file_button.setFixedWidth(button_width)
    group = QButtonGroup(page)
    group.setExclusive(True)
    group.addButton(command_button, 0)
    group.addButton(file_button, 1)
    switcher_layout.addWidget(command_button)
    switcher_layout.addWidget(file_button)
    switcher_layout.addStretch(1)
    stack = QStackedWidget(page)
    stack.setObjectName("shortcutCommandPageStack")
    stack.addWidget(build_command_items_page(window, stack))
    stack.addWidget(build_shortcut_files_page(window, stack))
    layout.addWidget(switcher, 0)
    layout.addWidget(stack, 1)
    command_button.setChecked(True)
    group.idClicked.connect(stack.setCurrentIndex)
    window._shortcut_command_stack = stack
    window._shortcut_command_buttons = (command_button, file_button)
    return page
