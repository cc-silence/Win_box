from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QFileDialog,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..config_manager import BASE_DIR, IMAGES_DIR, resolve_portable_path
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog
from modules.common_widgets.frameless_dialog import FramelessDialog
from .dialog_lifetime import temporary_dialog
from .settings_widgets import (
    create_dialog_ok_cancel_buttons,
    create_hint_label,
    create_settings_button,
    setup_name_input,
)


MATERIAL_ICON_DIR = BASE_DIR / "images" / "material_icons"
ICON_SUFFIXES = {".png", ".jpg", ".jpeg", ".ico", ".svg"}


def folder_icon_files():
    """返回可用于文件夹节点的内置图标文件列表。

    主要作用：图标选择窗口只展示 material_icons 里的 folder*.svg，避免把无关资源暴露给用户。
    输入参数：无。
    返回值：按文件名排序后的 Path 列表；资源目录不存在时返回空列表。
    副作用：只读取目录，不创建、修改或删除文件。
    """

    # 后续用户把更多 folder*.svg 或 folder*.png 放进这个目录后，重新打开窗口就能自动出现。
    if not MATERIAL_ICON_DIR.exists():
        return []
    files = []
    for pattern in ("folder*.svg", "folder*.png", "folder*.jpg", "folder*.jpeg", "folder*.ico"):
        files.extend(MATERIAL_ICON_DIR.glob(pattern))
    return sorted(files, key=lambda path: path.name.casefold())


class IconPickerDialog(FramelessDialog):
    """内置文件夹图标选择窗口。

    主要作用：展示 material_icons 下的文件夹图标，让用户为软件配置树文件夹选择图标。
    输入参数：current_icon 是当前图标路径；parent 是 Qt 父窗口。
    返回值：这是对话框类；用户确认后从 selected_icon 读取选中的图标路径。
    副作用：只修改当前对话框内的 selected_icon，不直接修改树节点或配置文件。
    """

    def __init__(self, current_icon="", parent=None):
        super().__init__("选择文件夹图标", parent)
        self.current_icon = str(current_icon or "")
        self.selected_icon = self.current_icon
        self.setMinimumSize(520, 420)
        self._setup_ui()

    def _setup_ui(self):
        # 延迟导入避免 common_widgets 聚合导入时反向加载 folder_dialogs 形成循环引用。
        from modules.common_widgets.bounce_scroll_area import BounceScrollArea

        hint = create_hint_label("选择一个内置文件夹图标，也可以从 images 目录选择用户自己的图标。", self)
        self.content_layout.addWidget(hint)

        scroll_area = BounceScrollArea(self)
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.NoFrame)
        icon_panel = QFrame(scroll_area)
        icon_panel.setObjectName("settingsPage")
        grid = QGridLayout(icon_panel)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setSpacing(10)

        self.icon_buttons = []
        for index, icon_path in enumerate(folder_icon_files()):
            button = QPushButton(icon_panel)
            button.setObjectName("iconPickerButton")
            button.setCheckable(True)
            button.setToolTip(icon_path.stem)
            button.setIcon(QIcon(str(icon_path)))
            button.setIconSize(QSize(28, 28))
            button.setFixedSize(58, 52)
            button.clicked.connect(lambda checked=False, p=icon_path: self._select_icon(p))
            if str(icon_path) == self.current_icon:
                button.setChecked(True)
            self.icon_buttons.append(button)
            grid.addWidget(button, index // 6, index % 6)

        grid.setRowStretch((len(self.icon_buttons) // 6) + 1, 1)
        scroll_area.setWidget(icon_panel)
        self.content_layout.addWidget(scroll_area, 1)

        self.ok_button, self.cancel_button = create_dialog_ok_cancel_buttons(self)
        self.external_button = create_settings_button("从 images 选择", self, "toolbar")
        self.external_button.setToolTip("从 WinBox_python/images 目录及其子目录选择 PNG、JPG、ICO 或 SVG 图标。")
        self.external_button.clicked.connect(self._choose_images_icon)
        self.button_layout.addWidget(self.external_button)
        self.button_layout.addSpacing(10)
        self.ok_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.reject)
        self.button_layout.addWidget(self.ok_button)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(self.cancel_button)

    def _select_icon(self, icon_path):
        # 保持单选效果：每次只允许一个图标处于选中状态。
        self.selected_icon = str(icon_path)
        for button in self.icon_buttons:
            button.setChecked(button.toolTip() == Path(icon_path).stem)

    def _choose_images_icon(self):
        """从 images 根目录选择用户图标。

        选择结果只保存在当前弹窗的 selected_icon 中，不会复制、改名或覆盖用户文件。
        如果文件选择器被用户导航到 images 外部，则拒绝该路径，保证软件配置中的资源可移植。
        """
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 images 图标",
            str(IMAGES_DIR),
            "图标文件 (*.png *.jpg *.jpeg *.ico *.svg);;所有文件 (*.*)",
        )
        if not file_path:
            return
        selected_path = Path(file_path).resolve(strict=False)
        images_root = IMAGES_DIR.resolve(strict=False)
        try:
            selected_path.relative_to(images_root)
        except ValueError:
            with temporary_dialog(MessageDialog(
                "图标位置不正确",
                "文件夹图标只能选择 WinBox_python/images 目录内的文件。\n"
                "请先把图标放入 images 或其子目录后再选择。",
                self,
            )) as dialog:
                dialog.exec()
            return
        if not selected_path.is_file():
            with temporary_dialog(MessageDialog("图标不可用", "选择的图标文件不存在或不可读取，请重新选择。", self)) as dialog:
                dialog.exec()
            return
        if selected_path.suffix.lower() not in ICON_SUFFIXES:
            with temporary_dialog(MessageDialog("图标格式不支持", "文件夹图标必须是 PNG、JPG、ICO 或 SVG 文件。", self)) as dialog:
                dialog.exec()
            return
        self.selected_icon = str(selected_path)
        self.accept()


class FolderEditDialog(FramelessDialog):
    """软件配置树文件夹的新建/编辑弹窗。

    主要作用：收集文件夹名称和内置图标路径，供软件配置树新增或编辑文件夹节点。
    输入参数：title 是窗口标题；folder_data 是已有文件夹数据，编辑时用于回显；parent 是父窗口。
    返回值：这是对话框类；用户确认后从 result_data 读取 name/icon。
    副作用：只修改对话框自身状态，不直接写入 software_items.json，也不直接更新树节点。
    """

    def __init__(self, title="新建文件夹", folder_data=None, parent=None):
        super().__init__(title, parent)
        self.folder_data = dict(folder_data or {})
        self.result_data = None
        self.icon_path = self.folder_data.get("icon", "")
        self.setMinimumSize(440, 220)
        self._setup_ui()
        self._load_values()

    def _setup_ui(self):
        form_frame = QFrame(self)
        form_frame.setObjectName("settingsPage")
        form_layout = QVBoxLayout(form_frame)
        form_layout.setContentsMargins(0, 10, 0, 0)
        form_layout.setSpacing(8)

        name_label = QLabel("文件夹名称", form_frame)
        self.name_input = QLineEdit(form_frame)
        setup_name_input(self.name_input)
        self.name_input.setPlaceholderText("请输入文件夹名称")
        self.name_input.setToolTip("文件夹名称只用于软件配置列表分类显示，可以按用途自行命名。")
        form_layout.addWidget(name_label)
        form_layout.addWidget(self.name_input)

        icon_row = QGridLayout()
        icon_row.setContentsMargins(0, 0, 0, 0)
        icon_row.setHorizontalSpacing(8)
        icon_row.setVerticalSpacing(0)
        self.icon_preview = QPushButton(form_frame)
        self.icon_preview.setObjectName("iconPreviewButton")
        self.icon_preview.setFixedSize(42, 42)
        # 不能禁用预览按钮：Qt 会把 disabled QPushButton 上的 QIcon 自动灰化，
        # 导致用户选择的彩色图标也显示成灰色。这里保持启用但不绑定点击行为。
        self.icon_preview.setFocusPolicy(Qt.NoFocus)
        self.icon_preview.setCursor(Qt.ArrowCursor)
        self.choose_icon_button = create_settings_button("选择内置图标", form_frame, "toolbar")
        self.choose_icon_button.clicked.connect(self._choose_icon)
        self.choose_external_icon_button = create_settings_button("选择 images 图标", form_frame, "toolbar")
        self.choose_external_icon_button.setToolTip(
            "从 WinBox_python/images 目录及其子目录选择用户自己的 PNG、JPG、ICO 或 SVG 图标。"
        )
        self.choose_external_icon_button.clicked.connect(self._choose_external_icon)
        icon_row.addWidget(QLabel("文件夹图标", form_frame), 0, 0)
        icon_row.addWidget(self.icon_preview, 0, 1)
        icon_row.addWidget(self.choose_icon_button, 0, 2)
        icon_row.addWidget(self.choose_external_icon_button, 0, 3)
        icon_row.setColumnStretch(4, 1)
        form_layout.addLayout(icon_row)

        self.content_layout.setContentsMargins(12, 0, 12, 8)
        self.content_layout.setSpacing(0)
        self.content_layout.addWidget(form_frame)
        self.content_layout.addStretch(1)

        self.ok_button, self.cancel_button = create_dialog_ok_cancel_buttons(self)
        self.ok_button.setDefault(True)
        self.ok_button.setAutoDefault(True)
        self.cancel_button.setAutoDefault(False)
        self.name_input.returnPressed.connect(self._accept)
        self.ok_button.clicked.connect(self._accept)
        self.cancel_button.clicked.connect(self.reject)
        self.button_layout.addWidget(self.ok_button)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(self.cancel_button)

    def _load_values(self):
        self.name_input.setText(self.folder_data.get("name", ""))
        if not self.icon_path:
            default_icon = MATERIAL_ICON_DIR / "folder.svg"
            self.icon_path = str(default_icon)
        self._refresh_icon_preview()

    def _choose_icon(self):
        with temporary_dialog(IconPickerDialog(self.icon_path, self)) as picker:
            if picker.exec() == IconPickerDialog.Accepted:
                self.icon_path = picker.selected_icon
                self._refresh_icon_preview()

    def _choose_external_icon(self):
        """从 images 根目录选择用户自己的文件夹图标。

        选择结果只更新当前编辑窗口的图标路径，点击“确定”后才会随文件夹配置保存。
        不会自动复制、改名或覆盖用户图标文件。
        """
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 images 图标",
            str(IMAGES_DIR),
            "图标文件 (*.png *.jpg *.jpeg *.ico *.svg);;所有文件 (*.*)",
        )
        if not file_path:
            return
        selected_path = Path(file_path).resolve(strict=False)
        images_root = IMAGES_DIR.resolve(strict=False)
        try:
            selected_path.relative_to(images_root)
        except ValueError:
            with temporary_dialog(MessageDialog(
                "图标位置不正确",
                "文件夹图标只能选择 WinBox_python/images 目录内的文件。\n"
                "请先把图标放入 images 或其子目录后再选择。",
                self,
            )) as dialog:
                dialog.exec()
            return
        if not selected_path.is_file():
            with temporary_dialog(MessageDialog("图标不可用", "选择的图标文件不存在或不可读取，请重新选择。", self)) as dialog:
                dialog.exec()
            return
        if selected_path.suffix.lower() not in ICON_SUFFIXES:
            with temporary_dialog(MessageDialog("图标格式不支持", "文件夹图标必须是 PNG、JPG、ICO 或 SVG 文件。", self)) as dialog:
                dialog.exec()
            return
        self.icon_path = str(selected_path)
        self._refresh_icon_preview()

    def _refresh_icon_preview(self):
        self.icon_preview.setIcon(self._preview_icon(self.icon_path))
        self.icon_preview.setIconSize(QSize(28, 28))

    def _preview_icon(self, icon_path):
        """返回文件夹预览图标。

        主要作用：默认 folder.svg 是单色灰图标，预览时绘制彩色文件夹，避免用户误以为图标损坏。
        输入参数：icon_path 是当前文件夹图标路径。
        返回值：QIcon。
        副作用：只在内存里绘制预览图，不修改 SVG 文件、配置或用户选择。
        """
        resolved_path = resolve_portable_path(icon_path)
        if resolved_path.name == "folder.svg":
            pixmap = QPixmap(28, 28)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)

            tab_path = QPainterPath()
            tab_path.addRoundedRect(4, 7, 9, 5, 1.5, 1.5)
            painter.fillPath(tab_path, QColor("#f6c85f"))

            body_path = QPainterPath()
            body_path.addRoundedRect(3, 10, 22, 13, 2.5, 2.5)
            painter.fillPath(body_path, QColor("#f2b84b"))
            painter.end()
            return QIcon(pixmap)
        return QIcon(str(resolved_path))

    def _accept(self):
        name = self.name_input.text().strip()
        if not name:
            self.name_input.setFocus()
            return
        self.result_data = {
            "name": name,
            "icon": self.icon_path,
        }
        self.accept()


class TextInputDialog(FramelessDialog):
    """通用文本输入弹窗。

    主要作用：替代 QInputDialog，提供统一 WinBox 无边框风格的单行文本输入。
    适用于需要让用户输入名称、路径等短文本的场景。

    特别注意：此类直接硬编码 QSS 到内部控件，不依赖 FramelessDialog 的 QSS 继承机制。
    因为 _inherit_parent_stylesheet 只取直接父控件的显式 styleSheet，当父控件本身
    没有显式样式表时（如 RenameRuleEditor），对话框会回到系统默认灰色背景。

    参数顺序（两种调用方式兼容）：
      dialog = TextInputDialog("标题", "提示", parent, default="默认值")
      dialog = TextInputDialog("标题", "提示", parent, text="默认值")

    placeholder 为输入框占位文字。label 是 message 的别名关键字参数（兼容旧调用）。
    返回值：exec() == Accepted 时 result_text 包含用户输入；Reject 时为空字符串。
    副作用：只显示模态弹窗，不修改配置、文件或业务数据。
    """

    def __init__(self, title, message, parent=None, default="", placeholder="", text=None, label=None):
        super().__init__(title, parent)
        self.setMinimumSize(420, 200)
        self.result_text = ""
        # 兼容旧调用：message 为空时尝试 label；default 为空时尝试 text
        message_text = label if (not message and label) else message
        default_text = text if (not default and text is not None) else default
        light_theme = self._detect_light_theme()
        self._setup_ui(message_text, default_text, placeholder)
        self._apply_inline_styles(light_theme)
        self._install_close_button_painter(light_theme)

    def _detect_light_theme(self):
        """沿父控件链检测亮/深色主题，委托给公共实现。"""
        from modules.dialog_theme import detect_light_theme
        return detect_light_theme(self)

    def _apply_inline_styles(self, light_theme):
        """直接设置内部控件 QSS，不依赖父控件样式表继承。"""
        if light_theme:
            frame_style = "background-color: #FFFFFF; border: 1px solid #cfd8e3; border-radius: 8px;"
            title_style = (
                "background-color: #FFFFFF; border-bottom: 1px solid #E5E7EB;"
                " border-top-left-radius: 8px; border-top-right-radius: 8px;"
            )
            self.title_label.setStyleSheet(
                "background: transparent; color: rgb(35, 39, 46);"
                " font: 10pt 'Microsoft YaHei', 'Segoe UI Semibold';"
            )
            input_style = (
                "QLineEdit {"
                "background-color: #FFFFFF;"
                " border: 2px solid rgb(142, 160, 184);"
                " border-radius: 5px;"
                " padding-left: 8px;"
                " min-height: 30px;"
                " color: rgb(35, 39, 46);"
                "}"
                "QLineEdit:focus { border: 2px solid rgb(0, 120, 212); }"
            )
        else:
            frame_style = "background-color: #1a1d23; border: 1px solid #2a2f36; border-radius: 8px;"
            title_style = (
                "background-color: #1a1d23; border-bottom: 1px solid #2a2f36;"
                " border-top-left-radius: 8px; border-top-right-radius: 8px;"
            )
            self.title_label.setStyleSheet(
                "background: transparent; color: #f1f3f5;"
                " font: 10pt 'Microsoft YaHei', 'Segoe UI Semibold';"
            )
            input_style = (
                "QLineEdit {"
                "background-color: #15181c;"
                " border: 2px solid #4a5568;"
                " border-radius: 5px;"
                " padding-left: 8px;"
                " min-height: 30px;"
                " color: #f1f3f5;"
                "}"
                "QLineEdit:focus { border: 2px solid #4aa3ff; }"
            )

        self.window_frame.setStyleSheet(f"QFrame#settingsWindowFrame {{ {frame_style} }}")
        self.title_bar.setStyleSheet(f"QFrame#settingsTitleBar {{ {title_style} }}")
        self.text_input.setStyleSheet(input_style)

    def _setup_ui(self, message, default, placeholder):
        self.close_btn.setText("")
        # 基类默认给内容区留灰色边距。此弹窗改为整块白底/深色底，内容缩进放在 form_frame 内部。
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(0)

        form_frame = QFrame(self)
        form_layout = QVBoxLayout(form_frame)
        form_layout.setContentsMargins(16, 12, 16, 10)
        form_layout.setSpacing(12)

        hint_label = QLabel(message, form_frame)
        hint_label.setObjectName("settingsHint")
        hint_label.setWordWrap(True)
        hint_label.setStyleSheet("background: transparent;")
        form_layout.addWidget(hint_label)

        self.text_input = QLineEdit(form_frame)
        self.text_input.setText(default)
        if placeholder:
            self.text_input.setPlaceholderText(placeholder)
        if default:
            self.text_input.selectAll()
        form_layout.addWidget(self.text_input)

        self.content_layout.addWidget(form_frame, 1)

        self.ok_button = create_settings_button("确定", self, "primary")
        self.cancel_button = create_settings_button("取消", self, "secondary")
        self.ok_button.setMinimumSize(88, 32)
        self.cancel_button.setMinimumSize(88, 32)
        self.ok_button.setDefault(True)
        self.ok_button.setAutoDefault(True)
        self.cancel_button.setAutoDefault(False)
        self.ok_button.clicked.connect(self._accept)
        self.cancel_button.clicked.connect(self.reject)
        self.text_input.returnPressed.connect(self._accept)
        self.button_layout.setContentsMargins(16, 8, 20, 14)
        self.button_layout.addWidget(self.ok_button)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(self.cancel_button)

    def _accept(self):
        text = self.text_input.text().strip()
        if not text:
            self.text_input.setFocus()
            return
        self.result_text = text
        self.accept()

    def _install_close_button_painter(self, light_theme=True):
        """给关闭按钮安装居中绘制逻辑。

        主要作用：不继承父 QSS 时关闭按钮图标丢失，此处用 QPainter 直接绘制 X。
        输入参数：light_theme 表示是否亮色主题。
        返回值：无。
        副作用：只覆盖当前弹窗关闭按钮的 paintEvent，不修改文件或配置。
        """
        from PySide6.QtGui import QPen
        from PySide6.QtCore import QPointF

        button = self.close_btn
        original_paint_event = button.paintEvent

        def paint_close(event):
            original_paint_event(event)
            painter = QPainter(button)
            painter.setRenderHint(QPainter.Antialiasing)
            pen = QPen(QColor("#5f697d" if light_theme else "#9aa4b2"))
            pen.setWidthF(1.8)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            center_x = button.width() / 2.0
            center_y = button.height() / 2.0
            half = 4.2
            painter.drawLine(QPointF(center_x - half, center_y - half), QPointF(center_x + half, center_y + half))
            painter.drawLine(QPointF(center_x + half, center_y - half), QPointF(center_x - half, center_y + half))
            painter.end()

        button.paintEvent = paint_close


