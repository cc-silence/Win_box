"""常用设置分隔符编辑弹窗。

主要作用：让用户新增或修改常用设置列表中的分隔符名称。
输入参数：parent 是设置窗口；name 是编辑时已有的分隔符名称，可以为空。
返回值：用户确认后通过 saved 信号返回名称，取消时不返回数据。
副作用：只修改弹窗控件状态，不直接写入配置；配置保存由调用方负责。
限制：名称允许为空，空名称在主界面只显示横线。
"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLineEdit, QLabel

from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.settings_pages.settings_widgets import (
    create_dialog_ok_cancel_buttons,
    create_hint_label,
    setup_name_input,
)


class QuickSettingsSeparatorDialog(FramelessDialog):
    """编辑常用设置分隔符名称的主题弹窗。"""

    saved = Signal(str)

    def __init__(self, parent=None, name=None):
        super().__init__("编辑分隔符" if name is not None else "添加分隔符", parent)
        self.name = name or ""
        self._setup_ui()

    def _setup_ui(self):
        """创建允许空名称的输入表单和确定/取消按钮。"""
        self.setMinimumWidth(440)
        self.content_layout.setContentsMargins(20, 14, 20, 8)
        self.content_layout.setSpacing(12)

        hint = QLabel("分隔符名称（可选）", self)
        hint.setObjectName("settingsSectionTitle")
        self.content_layout.addWidget(hint)
        self.content_layout.addWidget(
            create_hint_label("填写名称后靠左显示；留空时主界面只显示横向分隔线。", self)
        )

        self.name_edit = QLineEdit(self)
        setup_name_input(self.name_edit)
        self.name_edit.setText(self.name)
        self.name_edit.setPlaceholderText("例如：系统设置（可留空）")
        self.name_edit.setToolTip("可选。名称会显示在分隔线左侧，留空则只显示纯横线。")
        self.content_layout.addWidget(self.name_edit)
        self.content_layout.addStretch(1)

        ok_button, cancel_button = create_dialog_ok_cancel_buttons(self)
        ok_button.clicked.connect(self._accept)
        cancel_button.clicked.connect(self.reject)
        # FramelessDialog 已统一将 Enter 转为 dialogAcceptButton 点击。
        # 这里不能再单独连接 returnPressed，否则同一次 Enter 会保存两次分隔符。
        self.button_layout.addWidget(ok_button)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(cancel_button)

    def _accept(self):
        """确认名称并返回；空字符串是合法的纯横线分隔符。"""
        self.saved.emit(self.name_edit.text().strip())
        self.accept()
