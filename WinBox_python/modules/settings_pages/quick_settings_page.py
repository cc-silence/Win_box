import copy
import math
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QEvent, QMimeData, QPoint, QTimer, Qt, Signal
from PySide6.QtGui import QDrag, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from modules.common_widgets.combo_box import CommonComboBox as QComboBox
from modules.config_services.quick_settings_manager import (
    QuickSettingsItem,
    QuickSettingsManager,
)
from modules.config_manager import BASE_DIR, ConfigManager
from modules.config_manager import resolve_portable_path
from modules.common_widgets.common_dialogs import ConfirmDialog, MessageDialog
from modules.dialog_theme import create_themed_menu, detect_light_theme
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.quick_settings.quick_settings_resource_service import (
    DEFAULT_QUICK_SETTINGS_ICON_PATH,
    QuickSettingsResourceService,
)
from modules.settings_pages.dialog_form_helpers import create_dialog_path_input, form_row, path_row
from modules.settings_pages.quick_settings_resource_picker import QuickSettingsResourcePicker
from modules.settings_pages.quick_settings_separator_dialog import QuickSettingsSeparatorDialog
from modules.settings_pages.quick_settings_confirmation_editor import QuickSettingsConfirmationEditor
from modules.settings_pages.software_item_dialog_data import resolve_text_path
from modules.settings_pages.settings_widgets import (
    create_dialog_ok_cancel_buttons,
    create_settings_button,
    create_hint_label,
    create_separator,
    create_settings_scroll_page,
    create_settings_section_title,
    setup_name_input,
)
from modules.settings_pages.launcher_list_workspace import build_launcher_list_workspace
from modules.ui_scale_manager import UiScaleManager


# 图标目录（与软件配置列表相同）
MATERIAL_ICON_DIR = BASE_DIR / "images" / "material_icons"
APP_ICON_DIR = BASE_DIR / "images" / "icons"
ADD_ICON_PATH = APP_ICON_DIR / "cil-plus.png"
_ICON_PIXMAP_CACHE = {}
QUICK_SETTINGS_GRID_WIDTH = 132
QUICK_SETTINGS_GRID_HEIGHT = 84
QUICK_SETTINGS_GRID_ICON_SIZE = 32


def _icon_from_path(icon_path):
    """将路径转换为 QIcon，处理空路径或无效路径。"""
    if not icon_path:
        return QIcon()
    path = resolve_portable_path(icon_path)
    if not path.exists():
        return QIcon()
    return QIcon(str(path))


def _icon_pixmap_from_path(icon_path, size=44, dpr=1.0):
    """读取图标并统一为指定显示尺寸，避免不同源图片的画布比例影响视觉大小。

    参数：icon_path 是可移植图标路径，size 是卡片内图标的最大边长。
    返回值：等比缩放后的 QPixmap；资源无效时返回空图。
    副作用：只读取图片，不修改原始图标文件或配置。
    """
    path = resolve_portable_path(icon_path)
    cache_key = (str(path), int(size), float(dpr))
    cached = _ICON_PIXMAP_CACHE.get(cache_key)
    if cached is not None:
        return cached

    image = QImage(str(path))
    if image.isNull():
        _ICON_PIXMAP_CACHE[cache_key] = QPixmap()
        return QPixmap()

    # 很多 PNG 使用透明画布留白；先裁掉透明边界，再统一缩放，避免同样的 44px 显示出不同大小。
    # 先缩小再扫描透明边界，避免用户选择壁纸或截图后在主线程处理百万级像素。
    if image.hasAlphaChannel():
        scan_image = image.scaled(64, 64, Qt.KeepAspectRatio, Qt.FastTransformation) if max(image.width(), image.height()) > 64 else image
        left, top = scan_image.width(), scan_image.height()
        right = bottom = -1
        for y in range(scan_image.height()):
            for x in range(scan_image.width()):
                if scan_image.pixelColor(x, y).alpha() > 0:
                    left, top = min(left, x), min(top, y)
                    right, bottom = max(right, x), max(bottom, y)
        if right >= left and bottom >= top:
            sx, sy = image.width() / scan_image.width(), image.height() / scan_image.height()
            x, y = math.floor(left * sx), math.floor(top * sy)
            image = image.copy(x, y, math.ceil((right + 1) * sx) - x, math.ceil((bottom + 1) * sy) - y)

    pixmap = QPixmap.fromImage(image).scaled(
        min(round(size * dpr), max(image.width(), image.height())),
        min(round(size * dpr), max(image.width(), image.height())),
        Qt.KeepAspectRatio,
        Qt.SmoothTransformation,
    )
    pixmap.setDevicePixelRatio(dpr)
    if len(_ICON_PIXMAP_CACHE) >= 256:
        _ICON_PIXMAP_CACHE.clear()
    _ICON_PIXMAP_CACHE[cache_key] = pixmap
    return pixmap


class QuickSettingsEditDialog(FramelessDialog):
    """常用脚本项目编辑对话框。"""

    # 保存信号，传递编辑后的项目
    saved = Signal(object)

    def __init__(self, parent=None, item: Optional[QuickSettingsItem] = None):
        super().__init__("编辑常用脚本" if item else "添加常用脚本", parent, translucent_background=True)
        self.item = item
        self.confirmation_message = ""
        # 与软件下载项编辑共用 ConfigManager 的可移植路径解析规则。
        self.config_manager = ConfigManager()
        self.resource_picker = QuickSettingsResourcePicker(self)
        self._setup_ui()
        if item:
            self._load_item(item)

    def _setup_ui(self):
        """构建对话框界面"""
        self.setWindowTitle("编辑常用脚本" if self.item else "添加常用脚本")
        # 备注输入框本身较高，330px 会让默认窗口几乎只显示一项表单。提高默认高度，
        # 仍保留滚动区域供“启动选项”等低频内容按需查看。
        self.set_scaled_size((700, 500), (780, 620))

        # FramelessDialog 已经创建了窗口外壳，内容必须放入 content_layout，
        # 否则控件会落到外壳之外，表现为弹窗只有标题栏而没有表单。
        main_layout = self.content_layout
        main_layout.setContentsMargins(20, 12, 20, 8)
        main_layout.setSpacing(16)

        scroll_area, form_frame, form_layout = create_settings_scroll_page(
            self,
            spacing=10,
            margins=(0, 0, 18, 0),
        )
        main_layout.addWidget(scroll_area, 1)

        # 使用项目公共表单行，保持标签宽度、间距和输入框左边缘与其他弹窗一致。
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setSpacing(10)

        # 名称
        self.name_edit = QLineEdit(self)
        setup_name_input(self.name_edit)
        self.name_edit.setPlaceholderText("显示在按钮上的名称")
        self.name_edit.setToolTip("必填。填写用户在主界面按钮上看到的名称，例如“网络设置”或“任务管理器”。")
        form_layout.addLayout(form_row(self, "名称", self.name_edit))

        # 图标路径
        self.icon_edit, self.icon_browse_btn = create_dialog_path_input(
            self, "选择图标", "可选，图标文件路径"
        )
        self.icon_edit.setToolTip(
            "可选。选择 PNG 或 SVG 图标。建议使用项目 images 目录内的文件；"
            "WinBox 只保存路径，不会自动复制、改名或覆盖图标。"
        )
        self.icon_browse_btn.setToolTip("从 images 目录内选择 PNG、JPG、ICO 或 SVG 图标文件。")
        self.icon_browse_btn.clicked.connect(self.resource_picker.choose_icon)
        form_layout.addLayout(path_row(self, "图标", self.icon_edit, self.icon_browse_btn))

        # 目标类型
        self.type_combo = QComboBox(self)
        self.type_combo.addItems(["BAT 脚本", "PowerShell 脚本", "HTA 脚本", "EXE 程序"])
        self.type_combo.setToolTip(
            "选择目标文件类型。BAT 由 Windows 命令解释器运行，PowerShell 脚本由 powershell.exe 运行，"
            "HTA 由 mshta 运行，EXE 直接启动。类型必须与目标文件实际扩展名一致。"
        )
        form_layout.addLayout(form_row(self, "类型", self.type_combo))

        # 目标路径
        self.target_edit, self.target_browse_btn = create_dialog_path_input(
            self, "选择文件", "脚本或程序文件路径"
        )
        self.target_edit.setToolTip(
            "必填。选择实际要启动的 .bat、.ps1、.hta 或 .exe 文件。"
            "文件被移动或删除后，按钮会提示路径失效，需要重新选择。"
        )
        self.target_browse_btn.setToolTip("选择实际要启动的脚本或程序文件。")
        self.target_browse_btn.clicked.connect(self.resource_picker.choose_target)
        form_layout.addLayout(path_row(self, "路径", self.target_edit, self.target_browse_btn))

        # 备注只保存给用户看的快捷入口说明，主界面按钮会把它作为鼠标悬停提示。
        self.notes_edit = QTextEdit(self)
        self.notes_edit.setPlaceholderText("可选备注，例如用途、来源或使用注意事项")
        self.notes_edit.setFixedHeight(288)
        self.notes_edit.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.notes_edit.setToolTip("可选。这里的内容会显示为主界面常用脚本按钮的鼠标悬停提示。")
        form_layout.addLayout(form_row(self, "备注", self.notes_edit))

        self.confirmation_check = QCheckBox("运行前确认", self)
        self.confirmation_check.setToolTip("开启后，每次运行都需要阅读确认信息并勾选已了解。")
        self.confirmation_edit_button = create_settings_button("编辑确认信息", self, "secondary")
        self.confirmation_edit_button.setVisible(False)
        self.confirmation_check.toggled.connect(self.confirmation_edit_button.setVisible)
        self.confirmation_edit_button.clicked.connect(self._edit_confirmation_message)
        confirmation_row = QHBoxLayout()
        confirmation_row.addWidget(self.confirmation_check)
        confirmation_row.addWidget(self.confirmation_edit_button)
        confirmation_row.addStretch(1)
        form_layout.addLayout(form_row(self, "确认", confirmation_row))

        # 参数、工作目录和权限属于低频启动选项，单独分组后避免基础字段被说明文字打散。
        advanced_section = QFrame(form_frame)
        advanced_section.setObjectName("settingsActionPanel")
        advanced_layout = QVBoxLayout(advanced_section)
        advanced_layout.setContentsMargins(0, 4, 0, 0)
        advanced_layout.setSpacing(10)
        advanced_layout.addWidget(create_settings_section_title("启动选项", self))
        advanced_layout.addWidget(
            create_hint_label(
                "只有目标程序或脚本明确要求时才填写这些选项；普通快捷入口保持默认即可。",
                self,
            )
        )

        # 参数
        self.args_edit = QLineEdit(self)
        self.args_edit.setPlaceholderText("可选，传递给程序的参数")
        self.args_edit.setToolTip(
            "可选。填写目标程序或脚本支持的命令行参数，不要重复填写程序路径。"
            "例如程序帮助写明支持 --config config.ini --port 8080，就填写："
            "--config config.ini --port 8080。"
            "BAT 脚本中的 %1、%2 等位置参数也由这里传入。"
            "参数名称和格式必须以目标程序/脚本自己的帮助文档为准；不确定时留空。"
        )
        advanced_layout.addLayout(form_row(self, "参数", self.args_edit))
        advanced_layout.addWidget(
            create_hint_label(
                "参数由目标程序或脚本自己定义，不是 WinBox 的固定选项。"
                "例如目标程序帮助中写着 --config config.ini --port 8080，就填写这整段参数；"
                "BAT 脚本如果使用 %1、%2 等位置参数，也从这里传入。"
                "不知道目标支持哪些参数时留空，不能照抄别的软件参数。",
                self,
            )
        )

        # 工作目录
        advanced_layout.addWidget(create_separator(self))
        self.workdir_edit, self.workdir_browse_btn = create_dialog_path_input(
            self, "选择目录", "可选，留空使用默认目录"
        )
        self.workdir_edit.setToolTip(
            "可选。这里是目标启动时的当前目录，程序读取相对路径配置、图片或写入日志时可能会用到。"
            "留空时使用目标文件所在目录；只有目标程序文档要求固定启动目录时才需要填写。"
        )
        self.workdir_browse_btn.setToolTip("选择目标启动时使用的当前目录。")
        self.workdir_browse_btn.clicked.connect(self.resource_picker.choose_working_dir)
        advanced_layout.addLayout(path_row(self, "工作目录", self.workdir_edit, self.workdir_browse_btn))
        advanced_layout.addWidget(
            create_hint_label(
                "工作目录就是程序启动时看到的当前目录。"
                "程序用相对路径读取配置、图片或写日志时可能依赖它。"
                "留空时自动使用目标文件所在目录，只有程序文档明确要求其他目录时才填写。",
                self,
            )
        )

        # 以管理员身份运行
        advanced_layout.addWidget(create_separator(self))
        self.admin_check = QCheckBox("以管理员身份运行", self)
        self.admin_check.setToolTip(
            "只有目标程序明确要求管理员权限时才勾选。启动时会触发 Windows UAC 提示，"
            "不需要提权的程序建议保持关闭。"
        )
        advanced_layout.addLayout(form_row(self, "权限", self.admin_check))
        advanced_layout.addWidget(
            create_hint_label(
                "只有目标程序明确要求管理员权限时才开启。开启后 Windows 会弹出 UAC 权限确认，"
                "普通程序建议保持关闭。",
                self,
            )
        )

        form_layout.addWidget(advanced_section)

        # 按钮
        ok_btn, cancel_btn = create_dialog_ok_cancel_buttons(self)
        ok_btn.clicked.connect(self._on_ok)
        cancel_btn.clicked.connect(self.reject)
        self.button_layout.addWidget(ok_btn)
        self.button_layout.addSpacing(10)
        self.button_layout.addWidget(cancel_btn)

    def _edit_confirmation_message(self):
        """只在子窗口确定后更新草稿，取消时保留原文。"""
        dialog = QuickSettingsConfirmationEditor(self.confirmation_message, self)
        try:
            if dialog.exec() == dialog.Accepted:
                self.confirmation_message = dialog.message()
        finally:
            dialog.deleteLater()

    def _load_item(self, item: QuickSettingsItem):
        """加载现有项目到表单。

        配置文件中的路径保持 `{APP_DIR}` 等可移植形式；编辑表单显示解析后的绝对路径，
        便于用户确认当前实际文件位置。点击确定时由资源服务再次转换回可移植路径。
        """
        self.name_edit.setText(item.name)
        self.icon_edit.setText(resolve_text_path(item.icon_path, self.config_manager))
        self.target_edit.setText(resolve_text_path(item.target_path, self.config_manager))
        self.notes_edit.setPlainText(item.notes)
        self.args_edit.setText(item.arguments)
        self.workdir_edit.setText(resolve_text_path(item.working_dir, self.config_manager))
        self.admin_check.setChecked(item.admin_required)
        self.confirmation_message = item.confirmation_message
        self.confirmation_check.setChecked(item.confirmation_required)

        # 设置目标类型
        type_map = {"bat": 0, "ps1": 1, "hta": 2, "exe": 3}
        self.type_combo.setCurrentIndex(type_map.get(item.target_type, 3))

    def _on_ok(self):
        """确认按钮点击"""
        # 校验必填字段
        name = self.name_edit.text().strip()
        if not name:
            MessageDialog("错误", "名称不能为空", self).exec()
            return

        target_path = self.target_edit.text().strip()
        if not target_path:
            MessageDialog("错误", "目标路径不能为空", self).exec()
            return

        if self.confirmation_check.isChecked() and not self.confirmation_message.strip():
            MessageDialog("无法保存", "已开启运行前确认，请先点击“编辑确认信息”填写内容。", self).exec()
            return

        # 构建项目
        type_index = self.type_combo.currentIndex()
        type_map = {0: "bat", 1: "ps1", 2: "hta", 3: "exe"}
        target_type = type_map.get(type_index, "exe")

        try:
            icon_path = QuickSettingsResourceService.prepare_icon_path(self.icon_edit.text())
            target_path = QuickSettingsResourceService.prepare_target_path(target_path, target_type)
            working_dir = QuickSettingsResourceService.prepare_working_dir(self.workdir_edit.text())
        except ValueError as error:
            MessageDialog("无法保存快捷设置", str(error), self).exec()
            return

        item = QuickSettingsItem(
            name=name,
            target_type=target_type,
            target_path=target_path,
            icon_path=icon_path,
            notes=self.notes_edit.toPlainText().strip(),
            arguments=self.args_edit.text().strip(),
            working_dir=working_dir,
            admin_required=self.admin_check.isChecked(),
            confirmation_required=self.confirmation_check.isChecked(),
            confirmation_message=self.confirmation_message,
            pass_caller_desktop=self.item.pass_caller_desktop if self.item else False,
            item_id=self.item.id if self.item else None,
            sort_order=self.item.sort_order if self.item else 0,
        )
        self.saved.emit(item)
        self.accept()


class QuickSettingsGridItem(QFrame):
    """单个快捷设置项目的网格卡片"""

    clicked = Signal(str)  # 传递项目 ID
    double_clicked = Signal(str)
    context_requested = Signal(str, object)

    def __init__(self, item: QuickSettingsItem, parent=None, metrics=None):
        super().__init__(parent)
        self.item = item
        self.metrics = metrics or {
            "width": QUICK_SETTINGS_GRID_WIDTH,
            "height": QUICK_SETTINGS_GRID_HEIGHT,
            "icon_size": QUICK_SETTINGS_GRID_ICON_SIZE,
            "label_height": 32,
        }
        self._drag_start_position = QPoint()
        self._setup_ui()

    def _setup_ui(self):
        """构建卡片界面"""
        if self.item.is_separator:
            self._setup_separator_ui()
            return

        self.setObjectName("quickSettingsGridItem")
        self.setFixedSize(self.metrics["width"], self.metrics["height"])
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        tooltip = (self.item.notes or "").strip() or self.item.name
        if self.item.admin_required:
            tooltip = f"{tooltip}\n需要管理员权限"
        self.setToolTip(tooltip)

        layout = QVBoxLayout(self)
        UiScaleManager.for_widget(self).bind_layout(layout, margins=(4, 4, 4, 4), spacing=2)
        layout.addStretch(1)

        # 图标
        self.icon_label = QLabel(self)
        self.icon_label.setObjectName("quickSettingsGridIcon")
        self.icon_label.setAlignment(Qt.AlignCenter)
        self.icon_label.setFixedSize(self.metrics["icon_size"], self.metrics["icon_size"])
        # 图标只是展示内容，鼠标事件必须交给卡片本身处理双击编辑、右键菜单和拖拽。
        self.icon_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        icon_path = self.item.icon_path
        display_path = icon_path or str(DEFAULT_QUICK_SETTINGS_ICON_PATH)
        pixmap = _icon_pixmap_from_path(display_path, self.metrics["icon_size"], self.devicePixelRatioF())
        if not pixmap.isNull():
            self.icon_label.setPixmap(pixmap)
        else:
            self.icon_label.setText("设置")
        layout.addWidget(self.icon_label, 0, Qt.AlignHCenter)

        # 名称（最多两行）
        self.name_label = QLabel(self.item.name, self)
        self.name_label.setObjectName("quickSettingsGridName")
        self.name_label.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        self.name_label.setWordWrap(True)
        self.name_label.setFixedHeight(self.metrics["label_height"])
        # 名称标签同样不能截获右键/双击，否则用户点在文字上无法打开编辑入口。
        self.name_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        layout.addWidget(self.name_label, 0, Qt.AlignHCenter | Qt.AlignVCenter)
        layout.addStretch(1)

    def _setup_separator_ui(self):
        """构建设置页中的整行分隔符预览卡片。"""
        self.setObjectName("quickSettingsSeparatorGridItem")
        self.setFixedHeight(UiScaleManager.for_widget(self).px(44))
        self.setMinimumWidth(self.metrics["width"])
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(8)
        if self.item.name:
            name_label = QLabel(self.item.name, self)
            name_label.setObjectName("quickSettingsSeparatorLabel")
            name_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            name_label.setAttribute(Qt.WA_TransparentForMouseEvents)
            layout.addWidget(name_label, 0)

        line = QFrame(self)
        line.setObjectName("quickSettingsSeparatorLine")
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Plain)
        line.setAttribute(Qt.WA_TransparentForMouseEvents)
        layout.addWidget(line, 1)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_start_position = event.position().toPoint()
            self.clicked.emit(self.item.id)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """拖动超过系统阈值后启动内部排序拖拽。"""
        if not event.buttons() & Qt.LeftButton:
            super().mouseMoveEvent(event)
            return
        distance = (event.position().toPoint() - self._drag_start_position).manhattanLength()
        if distance < QApplication.startDragDistance():
            return
        drag = QDrag(self)
        mime_data = QMimeData()
        mime_data.setText(self.item.id)
        drag.setMimeData(mime_data)
        drag.exec(Qt.MoveAction)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.double_clicked.emit(self.item.id)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        """把卡片右键位置和项目 ID 交给设置页统一创建主题菜单。"""
        self.context_requested.emit(self.item.id, event.globalPos())
        event.accept()


class QuickSettingsGridWidget(QWidget):
    """快速设置网格显示控件"""

    item_clicked = Signal(str)
    item_double_clicked = Signal(str)
    add_requested = Signal(object)
    context_requested = Signal(str, object)
    items_reordered = Signal(object)

    def __init__(self, parent=None, metrics=None):
        super().__init__(parent)
        self._items: List[QuickSettingsItem] = []
        self.metrics = metrics or {
            "width": QUICK_SETTINGS_GRID_WIDTH,
            "height": QUICK_SETTINGS_GRID_HEIGHT,
            "icon_size": QUICK_SETTINGS_GRID_ICON_SIZE,
            "label_height": 32,
        }
        self._columns = 1
        self._scroll_viewport = None
        self._refresh_pending = False
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self._grid_layout = QGridLayout(self)
        self._grid_layout.setSpacing(8)
        self._grid_layout.setContentsMargins(0, 0, 0, 12)
        self._grid_layout.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.setAcceptDrops(True)
        self._drop_indicator = QFrame(self)
        self._drop_indicator.setObjectName("quickSettingsDropIndicator")
        self._drop_indicator.setFixedWidth(3)
        self._drop_indicator.hide()
        self._base_metrics = dict(self.metrics)
        self._scale_signature = None
        self._refresh_scaled_metrics()

    def _refresh_scaled_metrics(self):
        """从基准计算卡片及两行文字空间，列数与加号入口共用同一尺寸。"""
        scale = UiScaleManager.for_widget(self)
        signature = (scale.global_scale, self.font().toString(), self.fontMetrics().lineSpacing())
        if signature == self._scale_signature:
            return False
        self._scale_signature = signature
        self.metrics = {key: scale.px(value) for key, value in self._base_metrics.items()}
        self.metrics["label_height"] = max(self.metrics["label_height"], self.fontMetrics().lineSpacing() * 2 + scale.px(2))
        self.metrics["height"] = max(self.metrics["height"], self.metrics["icon_size"] + self.metrics["label_height"] + scale.px(10))
        scale.bind_layout(self._grid_layout, spacing=8, margins=(0, 0, 0, 12))
        self._columns = self._column_count(self.width())
        return True

    def _column_count(self, width):
        spacing = self._grid_layout.spacing()
        return max(1, (width + spacing) // (self.metrics["width"] + spacing))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange) and hasattr(self, "_base_metrics"):
            if self._refresh_scaled_metrics():
                self._queue_grid_refresh()

    def set_items(self, items: List[QuickSettingsItem]):
        """设置项目列表，并在布局稳定后合并刷新网格。

        参数：items 是当前应显示的快捷设置条目。
        返回值：无。
        副作用：更新内存条目，并在下一轮事件循环创建或替换卡片控件。
        调用限制：不能在这里立即重建网格。页面刚加入堆栈时会连续收到尺寸事件，
        立即构建会让所有图标反色和卡片布局重复执行两次。
        """
        self._items = items
        self._queue_grid_refresh()

    def _queue_grid_refresh(self):
        """合并同一轮事件循环内的多次网格刷新请求。

        参数：无。返回值：无。
        副作用：安排一次单次计时器；最终刷新会按页面实际宽度生成卡片。
        调用限制：尺寸变化、首次加载和数据保存都走此入口，避免重复逐像素处理图标。
        """
        if self._refresh_pending:
            return
        self._refresh_pending = True
        QTimer.singleShot(0, self._refresh_after_layout)

    def _refresh_after_layout(self):
        """在 Qt 完成布局后按最终列数创建一次网格。"""
        self._refresh_pending = False
        self._refresh_scaled_metrics()
        self._columns = self._column_count(self.width())
        self._refresh_grid()

    def resizeEvent(self, event):
        """根据网格可用宽度重新计算列数，窗口缩放时保持卡片自然排列。"""
        columns = self._column_count(self.width())
        if columns != self._columns:
            self._columns = columns
            self._queue_grid_refresh()
        super().resizeEvent(event)

    def eventFilter(self, watched, event):
        """把网格宽度锁定到滚动视口，避免纵向滚动条出现后右侧卡片被覆盖。"""
        if event.type() == QEvent.Resize and watched is self._scroll_viewport:
            viewport_width = max(1, watched.width())
            if self.width() != viewport_width:
                self.setFixedWidth(viewport_width)
            columns = self._column_count(viewport_width)
            if columns != self._columns:
                self._columns = columns
                self._queue_grid_refresh()
        return super().eventFilter(watched, event)

    def dragEnterEvent(self, event):
        """只接受本网格卡片发出的项目 ID 拖拽。"""
        if event.mimeData().hasText():
            self._update_drop_indicator(event.position().toPoint())
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasText():
            self._update_drop_indicator(event.position().toPoint())
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        """按释放位置计算新顺序，并交给页面保存配置。"""
        self._drop_indicator.hide()
        item_id = event.mimeData().text().strip()
        ids = [item.id for item in self._items]
        if item_id not in ids:
            event.ignore()
            return

        source_index = ids.index(item_id)
        target_index = self._target_index(event.position().toPoint(), ids)

        ids.pop(source_index)
        if source_index < target_index:
            target_index -= 1
        target_index = max(0, min(target_index, len(ids)))
        ids.insert(target_index, item_id)
        if ids != [item.id for item in self._items]:
            self.items_reordered.emit(ids)
        event.acceptProposedAction()

    def _target_index(self, position, ids):
        """计算拖放插入位置；落在分隔符上时固定插入到其后方。"""
        target_card = self._card_at(position)
        if target_card is None:
            return len(ids)

        target_index = ids.index(target_card.item.id)
        if target_card.item.is_separator:
            # 分隔符是分组边界，拖到它上面应明确表示“放入该分组下面”。
            return target_index + 1

        center = target_card.geometry().center()
        return target_index + (1 if position.x() > center.x() else 0)

    def dragLeaveEvent(self, event):
        self._drop_indicator.hide()
        event.accept()

    def _update_drop_indicator(self, position):
        """显示插入提示；分隔符目标使用横线提示其下方分组位置。"""
        target_card = self._card_at(position)
        if target_card is not None:
            rect = target_card.geometry()
            if target_card.item.is_separator:
                self._drop_indicator.setFixedWidth(max(3, rect.width()))
                self._drop_indicator.setGeometry(rect.left(), rect.bottom() + 1, rect.width(), 3)
                self._drop_indicator.show()
                self._drop_indicator.raise_()
                return

            self._drop_indicator.setFixedWidth(3)
            x = rect.left() if position.x() <= rect.center().x() else rect.right() + 1
            self._drop_indicator.setGeometry(x, rect.top() + 4, 3, rect.height() - 8)
        else:
            cards = self.findChildren(QuickSettingsGridItem)
            if not cards:
                return
            last = max(cards, key=lambda card: (card.geometry().top(), card.geometry().right()))
            rect = last.geometry()
            self._drop_indicator.setFixedWidth(3)
            self._drop_indicator.setGeometry(rect.right() + 1, rect.top() + 4, 3, rect.height() - 8)
        self._drop_indicator.show()
        self._drop_indicator.raise_()

    def _card_at(self, position):
        """返回释放位置下的卡片；落在加号或空白处时返回 None。"""
        for card in self.findChildren(QuickSettingsGridItem):
            if card.geometry().contains(position):
                return card
        return None

    def _refresh_grid(self):
        """刷新网格显示"""
        # 清除所有控件
        while self._grid_layout.count():
            item = self._grid_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

        # 分隔符独占一行。每组先排列全部快捷设置，最后才放一个加号入口。
        columns = self._columns
        row = 0
        col = 0

        def add_group_button(separator_id):
            nonlocal row, col
            group_add_btn = self._create_add_button(
                "在此分组添加快捷设置" if separator_id else "添加未分类快捷设置",
                lambda checked=False, group_id=separator_id: self.add_requested.emit(group_id),
            )
            self._grid_layout.addWidget(group_add_btn, row, col)
            if columns == 1 or col + 1 >= columns:
                row += 1
                col = 0
            else:
                col += 1

        def add_action_card(action_item):
            """将一个快捷设置卡片排入当前分组的下一格。"""
            nonlocal row, col
            card = QuickSettingsGridItem(action_item, self, self.metrics)
            card.clicked.connect(self.item_clicked)
            card.double_clicked.connect(self.item_double_clicked)
            card.context_requested.connect(self.context_requested)
            self._grid_layout.addWidget(card, row, col)
            col += 1
            if col >= columns:
                row += 1
                col = 0

        def finish_group(actions, separator_id, show_empty_group_button=False):
            """排完当前分组的按钮后，在末尾添加该分组唯一的加号。"""
            for action_item in actions:
                add_action_card(action_item)
            if actions or show_empty_group_button:
                add_group_button(separator_id)

        current_actions = []
        current_separator_id = None
        has_separator = False
        for item in self._items:
            if item.is_separator:
                # 第一个分隔符上方是未分类分组；只有已有按钮时才显示它的加号。
                finish_group(current_actions, current_separator_id, current_separator_id is not None)
                if col:
                    row += 1
                    col = 0
                card = QuickSettingsGridItem(item, self)
                card.clicked.connect(self.item_clicked)
                card.double_clicked.connect(self.item_double_clicked)
                card.context_requested.connect(self.context_requested)
                # 分隔符是分组边界，必须铺满整个网格视口，不能只跟随当前按钮列数。
                card.setFixedWidth(max(1, self.width()))
                self._grid_layout.addWidget(card, row, 0, 1, columns)
                row += 1
                has_separator = True
                current_separator_id = item.id
                current_actions = []
            else:
                current_actions.append(item)

        # 最后一个分隔符下方的分组，即使暂时没有快捷设置，也保留一个加号。
        finish_group(current_actions, current_separator_id, has_separator or not self._items)
        # 显式保留内容高度，保证底部分组加号不会被滚动视口直接裁掉。
        self.setMinimumHeight(self._grid_layout.sizeHint().height())

    def _create_add_button(self, tooltip, callback):
        """创建网格中的加号空白格，并绑定对应分组的添加回调。"""
        add_btn = QPushButton("+", self)
        add_btn.setObjectName("quickSettingsAddButton")
        add_btn.setFixedSize(self.metrics["width"], self.metrics["height"])
        add_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.setToolTip(tooltip)
        add_btn.clicked.connect(callback)
        return add_btn


def build_quick_settings_page(window):
    """构建常用脚本列表，并复用启动器列表公共工作区。"""
    # 设置窗口会在页面延迟创建前先建立管理器，确保取消/确定始终操作同一份配置实例。
    if not hasattr(window, "_quick_settings_manager"):
        window._quick_settings_manager = QuickSettingsManager()
    action_specs = (
        ("scripts", "打开脚本文件夹", "打开 user_scripts\\setting 文件夹，常用脚本脚本放在这里。", lambda: window._open_local_folder(BASE_DIR / "user_scripts" / "setting")),
        ("images", "打开图片文件夹", "打开 images 文件夹，常用脚本按钮使用的图标从这里选择。", window._open_images_dir),
        ("export", "导出预设", "导出当前常用脚本列表、分组、备注和所需资源。", window._export_quick_settings),
        ("import", "导入预设", "按名称合并常用脚本列表：同名项目更新，不同名称项目保留并追加；相同目标资源按内容判断是否覆盖。", window._import_quick_settings),
        ("import_item", "导入单个预设", "导入一个常用脚本预设：同名项目更新，不同名称项目追加到当前列表末尾。", window._import_quick_setting_item),
        ("separator", "添加分隔符", "添加一个可自定义名称的横向分隔符，用于区分主界面功能类别。", lambda: _add_quick_settings_separator(window)),
    )
    page, grid_widget, _buttons = build_launcher_list_workspace(
        window.pages,
        "管理主界面「常用脚本」区域的快捷按钮。点击按钮可运行 BAT 脚本、HTA 脚本或 EXE 程序。",
        action_specs,
        QuickSettingsGridWidget,
    )
    # SettingsWindow 底部的“确定”统一负责提交设置并通知主界面刷新。
    window._quick_settings_grid = grid_widget

    # 加载数据
    _load_quick_settings_data(window)

    # 连接网格编辑信号；项目改动会先写入配置，最终由外层“确定”统一通知主界面。
    grid_widget.add_requested.connect(lambda separator_id: _add_quick_settings_item(window, separator_id))
    grid_widget.item_double_clicked.connect(lambda item_id: _edit_quick_settings_item(window, item_id))
    grid_widget.context_requested.connect(lambda item_id, pos: _show_quick_settings_context_menu(window, item_id, pos))
    grid_widget.items_reordered.connect(lambda ids: _reorder_quick_settings_items(window, ids))

    return page


def _load_quick_settings_data(window):
    """加载快速设置数据到页面"""
    manager = window._quick_settings_manager
    items = manager.get_items()
    window._quick_settings_grid.set_items(items)


def restore_quick_settings(window, snapshot):
    """恢复设置编辑会话开始时的常用脚本配置和网格显示。

    参数：window 是 SettingsWindow；snapshot 是打开设置窗口时保存的配置字典。
    返回值：无。
    副作用：写回 quick_settings.json，并刷新当前设置页；用于点击外层“取消”。
    """
    window._quick_settings_manager.save(copy.deepcopy(snapshot))
    # 页面可能尚未访问过；此时只恢复文件，等用户首次打开页面再读取即可。
    if hasattr(window, "_quick_settings_grid"):
        _load_quick_settings_data(window)


def _show_quick_settings_context_menu(window, item_id, global_pos):
    """显示设置页卡片菜单，并委托现有编辑、删除、排序函数执行操作。"""
    menu = create_themed_menu(window, detect_light_theme(window))
    item = next((item for item in window._quick_settings_manager.get_items() if item.id == item_id), None)
    if item is None:
        return
    edit_action = menu.addAction("重命名" if item.is_separator else "编辑")
    delete_action = menu.addAction("删除")
    menu.addSeparator()
    export_action = None
    if not item.is_separator:
        export_action = menu.addAction("导出该常用脚本预设")
        menu.addSeparator()
    move_up_action = menu.addAction("上移")
    move_down_action = menu.addAction("下移")
    action = menu.exec(global_pos)
    if action == edit_action:
        _edit_quick_settings_item(window, item_id)
    elif action == delete_action:
        _delete_quick_settings_item(window, item_id)
    elif action == export_action:
        window._export_quick_setting_item(item.to_dict())
    elif action == move_up_action:
        _move_quick_settings_item(window, item_id, -1)
    elif action == move_down_action:
        _move_quick_settings_item(window, item_id, 1)


def _add_quick_settings_item(window, separator_id=None):
    """添加新的快捷设置项目；有分组 ID 时追加到对应分隔符下方。"""
    dialog = QuickSettingsEditDialog(window)
    dialog.saved.connect(lambda item: _on_item_added(window, item, separator_id))
    dialog.exec()
    _restore_parent_window(window)


def _add_quick_settings_separator(window):
    """打开分隔符输入弹窗，并把确认结果追加到列表末尾。"""
    dialog = QuickSettingsSeparatorDialog(window)
    dialog.saved.connect(lambda name: _on_separator_added(window, name))
    dialog.exec()
    _restore_parent_window(window)


def _on_separator_added(window, name):
    """创建允许空名称的分隔符条目并刷新设置页。"""
    item = QuickSettingsItem(
        name=name,
        target_type="separator",
        target_path="",
        entry_type="separator",
    )
    window._quick_settings_manager.add_item(item)
    _load_quick_settings_data(window)


def _on_item_added(window, item: QuickSettingsItem, separator_id=None):
    """处理新添加的项目，并按入口位置写入对应分组。"""
    manager = window._quick_settings_manager
    manager.add_item_after_separator(item, separator_id)
    _load_quick_settings_data(window)


def _edit_quick_settings_item(window, item_id: str):
    """编辑快捷设置项目"""
    manager = window._quick_settings_manager
    items = manager.get_items()
    item = next((i for i in items if i.id == item_id), None)
    if not item:
        return
    if item.is_separator:
        dialog = QuickSettingsSeparatorDialog(window, item.name)
        dialog.saved.connect(lambda name: _on_separator_updated(window, item, name))
        dialog.exec()
        _restore_parent_window(window)
        return
    dialog = QuickSettingsEditDialog(window, item)
    dialog.saved.connect(lambda updated_item: _on_item_updated(window, updated_item))
    dialog.exec()
    _restore_parent_window(window)


def _restore_parent_window(window):
    """子弹窗关闭后恢复设置窗口前台状态，避免被其他应用压到后面。"""
    if window is None:
        return
    # SettingsWindow 在主界面中是隐藏的配置宿主，真正需要激活的是它承载的主窗口。
    if hasattr(window, "window_frame") and window.window_frame.parent() is not window:
        target = window.window_frame.window()
    else:
        target = window
    if target.isMinimized():
        target.setWindowState(target.windowState() & ~Qt.WindowMinimized)
    if not target.isVisible():
        target.show()
    target.raise_()
    target.activateWindow()


def _on_item_updated(window, item: QuickSettingsItem):
    """处理更新后的项目"""
    manager = window._quick_settings_manager
    manager.update_item(item)
    _load_quick_settings_data(window)


def _on_separator_updated(window, item: QuickSettingsItem, name: str):
    """保存分隔符名称；空名称代表纯横线。"""
    item.name = name
    window._quick_settings_manager.update_item(item)
    _load_quick_settings_data(window)


def _move_quick_settings_item(window, item_id, direction):
    """按方向调整设置页卡片顺序并立即保存。"""
    manager = window._quick_settings_manager
    items = manager.get_items()
    ids = [item.id for item in items]
    if item_id not in ids:
        return
    index = ids.index(item_id)
    target_index = index + direction
    if target_index < 0 or target_index >= len(ids):
        return
    ids[index], ids[target_index] = ids[target_index], ids[index]
    manager.reorder_items(ids)
    _load_quick_settings_data(window)


def _reorder_quick_settings_items(window, ordered_ids):
    """保存设置页拖拽产生的新顺序并刷新网格。"""
    window._quick_settings_manager.reorder_items(list(ordered_ids))
    _load_quick_settings_data(window)


def _delete_quick_settings_item(window, item_id: str):
    """删除快捷设置项目"""
    manager = window._quick_settings_manager
    item = next((item for item in manager.get_items() if item.id == item_id), None)
    if item is None:
        return
    message = "确定要删除这个分隔符吗？" if item.is_separator else "确定要删除这个快捷设置吗？"
    result = ConfirmDialog("确认删除", message, window)
    if result.exec() == ConfirmDialog.Accepted:
        manager.delete_item(item_id)
        _load_quick_settings_data(window)
