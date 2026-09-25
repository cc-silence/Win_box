from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QHeaderView,
    QTextEdit,
    QTreeWidget,
    QVBoxLayout,
)

from modules.update_services.update_settings_manager import DEFAULT_PACKAGE_EXTENSIONS
from modules.common_widgets.auto_hide_scroll_bar import AutoHideScrollBar
from modules.common_widgets.combo_box import ComboPopupDelegate
from modules.ui_scale_manager import UiScaleManager
from .settings_widgets import (
    create_hint_label,
    create_separator,
    create_settings_button,
    create_settings_section_title,
    create_settings_scroll_page,
    create_warning_label,
    setup_code_input,
    setup_name_input,
)


def build_update_page(window):
    """创建设置窗口里的“更新设置”页面。

    主要作用：配置更新包扫描扩展名和更新界面的动态显示位置。
    输入参数：window 是 SettingsWindow，提供统一样式 helper 和配置管理器。
    返回值：QScrollArea 页面控件。
    副作用：会把控件挂到 window 上，便于 SettingsWindow 加载/保存。
    """
    page, container, layout = create_settings_scroll_page(window.pages)

    ext_title = create_settings_section_title("更新包识别规则", container)
    layout.addWidget(ext_title)

    default_ext = create_hint_label(
        "默认识别扩展名：" + ", ".join(DEFAULT_PACKAGE_EXTENSIONS),
        container,
    )
    layout.addWidget(default_ext)

    window.update_custom_ext_input = QTextEdit(container)
    setup_code_input(window.update_custom_ext_input)
    window.update_custom_ext_input.setPlaceholderText("一行一个扩展名，例如 .msix")
    UiScaleManager.for_widget(container).bind_metrics(window.update_custom_ext_input, fixed_height=120)
    window.update_custom_ext_input.setVerticalScrollBar(
        AutoHideScrollBar(Qt.Vertical, window.update_custom_ext_input)
    )
    window.update_custom_ext_input.setHorizontalScrollBar(
        AutoHideScrollBar(Qt.Horizontal, window.update_custom_ext_input)
    )
    window.update_custom_ext_input.setToolTip(
        "更新界面会扫描这些额外扩展名。默认扩展名始终保留；不懂时这里留空即可。"
    )
    layout.addWidget(window.update_custom_ext_input)

    layout.addWidget(create_separator(container))

    pos_title = create_settings_section_title("显示位置管理", container)
    layout.addWidget(pos_title)

    pos_hint = create_hint_label(
        "这里定义软件更新页面上方的标签。第二列勾选的位置仅在主机模式显示；未勾选的位置"
        "仅在普通模式显示。“全部软件”始终保留。下载项编辑里的“显示位置”会读取这里的列表。",
        container,
    )
    layout.addWidget(pos_hint)

    list_and_buttons = QHBoxLayout()
    list_and_buttons.setContentsMargins(0, 0, 0, 0)
    list_and_buttons.setSpacing(8)

    window.update_positions_list = QTreeWidget(container)
    window.update_positions_list.setObjectName("settingsListPanel")
    window.update_positions_list.setColumnCount(2)
    window.update_positions_list.setItemDelegateForColumn(1, ComboPopupDelegate(window.update_positions_list))
    window.update_positions_list.setHeaderLabels(["显示位置", "主机模式专用"])
    window.update_positions_list.header().setSectionResizeMode(0, QHeaderView.Stretch)
    window.update_positions_list.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
    # 位置列表内容较短时不保留空白轨道，避免默认隐藏的滚动条露出两道背景色条。
    window.update_positions_list.setVerticalScrollBar(
        AutoHideScrollBar(Qt.Vertical, window.update_positions_list, reserve_space=False)
    )
    window.update_positions_list.setHorizontalScrollBar(
        AutoHideScrollBar(Qt.Horizontal, window.update_positions_list, reserve_space=False)
    )
    window.update_positions_list.setEditTriggers(QTreeWidget.DoubleClicked | QTreeWidget.EditKeyPressed)
    window.update_positions_list.setContextMenuPolicy(Qt.CustomContextMenu)
    window.update_positions_list.setToolTip(
        "第一列是更新页面标签名称。第二列勾选后，该标签仅在主机模式显示；"
        "不勾选则仅在普通模式显示。“全部软件”标签始终显示。"
    )
    list_and_buttons.addWidget(window.update_positions_list, 1)

    right_buttons = QVBoxLayout()
    right_buttons.setContentsMargins(0, 0, 0, 0)
    right_buttons.setSpacing(6)
    window.update_position_rename_btn = create_settings_button("重命名", container, "toolbar")
    window.update_position_delete_btn = create_settings_button("删除", container, "danger")
    window.update_position_default_btn = create_settings_button("设为默认", container, "toolbar")
    right_buttons.addWidget(window.update_position_rename_btn)
    right_buttons.addWidget(window.update_position_delete_btn)
    right_buttons.addWidget(window.update_position_default_btn)
    right_buttons.addStretch(1)
    list_and_buttons.addLayout(right_buttons)
    layout.addLayout(list_and_buttons, 1)

    window.update_position_message = create_warning_label("", container, hidden=True)
    layout.addWidget(window.update_position_message)

    position_bottom = QHBoxLayout()
    position_bottom.setContentsMargins(0, 0, 0, 0)
    position_bottom.setSpacing(8)
    window.update_position_name_input = QLineEdit(container)
    setup_name_input(window.update_position_name_input)
    window.update_position_name_input.setPlaceholderText("例如 便携软件")
    window.update_position_add_btn = create_settings_button("新增", container, "primary")
    position_bottom.addWidget(window.update_position_name_input, 1)
    position_bottom.addWidget(window.update_position_add_btn)
    layout.addLayout(position_bottom)

    layout.addStretch()
    return page
