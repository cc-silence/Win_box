"""常用设置和常用命令列表共用的设置页工作区。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QScrollArea, QVBoxLayout

from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.settings_pages.settings_widgets import (
    create_hint_label,
    create_settings_button,
    create_settings_content_panel,
    create_settings_scroll_page,
)


def build_launcher_list_workspace(parent, hint_text, action_specs, grid_factory):
    """创建统一的启动器列表页面结构。

    参数：parent 是设置页堆栈；hint_text 是页面说明；action_specs 是按钮配置列表；
    grid_factory 接收滚动区域并返回共享网格控件。
    返回值：(page, grid, buttons)，buttons 以 action_specs 的 key 为键。
    副作用：创建操作栏、带边框网格容器和公共自动隐藏滚动条，不保存配置。
    调用限制：grid_factory 返回的网格需支持 _scroll_viewport 属性和 set_items() 方法。
    """
    page, container, layout = create_settings_scroll_page(parent)
    # 部分二级页面只需要导航和工作区；空说明不创建 QLabel，避免留下无意义留白。
    if hint_text:
        layout.addWidget(create_hint_label(hint_text, container))

    action_column = QVBoxLayout()
    action_column.setContentsMargins(0, 0, 0, 0)
    action_column.setSpacing(6)
    buttons = {}
    for key, text, tooltip, callback in action_specs:
        button = create_settings_button(text, container, "toolbar")
        button.setToolTip(tooltip)
        button.clicked.connect(callback)
        buttons[key] = button
        action_column.addWidget(button)
    action_column.addStretch(1)

    grid_panel, grid_panel_layout = create_settings_content_panel(container)
    grid_scroll = QScrollArea(grid_panel)
    grid_scroll.setObjectName("quickSettingsGridScrollArea")
    grid_scroll.setWidgetResizable(True)
    grid_scroll.setFrameShape(QScrollArea.NoFrame)
    grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    grid_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
    grid_scroll.setVerticalScrollBar(AutoHideScrollBar(Qt.Vertical, grid_scroll, reserve_space=True))
    grid = grid_factory(grid_scroll)
    grid_scroll.setWidget(grid)
    grid._scroll_viewport = grid_scroll.viewport()
    grid_scroll.viewport().installEventFilter(grid)
    grid_panel_layout.addWidget(grid_scroll, 1)

    grid_area = QHBoxLayout()
    grid_area.setContentsMargins(0, 0, 0, 0)
    grid_area.setSpacing(12)
    grid_area.addLayout(action_column, 0)
    grid_area.addWidget(grid_panel, 1)
    layout.addLayout(grid_area, 1)
    return page, grid, buttons
