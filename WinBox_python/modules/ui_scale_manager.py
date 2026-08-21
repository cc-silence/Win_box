from PySide6.QtCore import QSize
from PySide6.QtGui import QFont

from .app_settings import Settings


class UiScaleManager:
    # WinBox 的界面缩放管理器。
    # 这里不修改系统 DPI，也不直接散落修改每个控件，而是集中把“百分比”转换成字体、间距和控件尺寸。
    GLOBAL_MIN = 80
    GLOBAL_MAX = 150
    TREE_MIN = 80
    TREE_MAX = 160

    FONT_SIZE_MIN = 8
    FONT_SIZE_MAX = 18

    def __init__(self, global_scale=100, font_family="default", font_size=10):
        self.global_scale = self.clamp_global_scale(global_scale)
        self.font_family = font_family
        self.font_size = self.clamp_font_size(font_size)

    @staticmethod
    def clamp_global_scale(value):
        # 全局缩放用于主窗口、设置窗口和新写界面，范围过大会破坏旧模板布局，所以第一版限制到 80%-150%。
        try:
            scale = int(value)
        except (TypeError, ValueError):
            scale = 100
        return max(UiScaleManager.GLOBAL_MIN, min(UiScaleManager.GLOBAL_MAX, scale))

    @staticmethod
    def clamp_tree_scale(value):
        # 软件树需要给近视用户更大的行高，也需要给信息密集用户更紧凑的显示，所以范围比全局缩放稍宽。
        try:
            scale = int(value)
        except (TypeError, ValueError):
            scale = 100
        return max(UiScaleManager.TREE_MIN, min(UiScaleManager.TREE_MAX, scale))

    @staticmethod
    def clamp_font_size(value):
        """限制用户自定义字体尺寸。

        输入参数：
            value: settings.ini 里读取到的字号，可能是字符串或数字。
        返回：
            8-18 之间的整数 point size。
        副作用：
            无，只做数值校验。
        """
        try:
            size = int(value)
        except (TypeError, ValueError):
            size = 10
        return max(UiScaleManager.FONT_SIZE_MIN, min(UiScaleManager.FONT_SIZE_MAX, size))

    def _resolved_font(self):
        # 把 font_family 代码解析成实际字体名，供 QSS 生成器使用。
        if self.font_family == "bold":
            return "Microsoft YaHei"
        elif self.font_family and self.font_family not in ("default", "bold"):
            return self.font_family
        # Windows 上 Segoe UI 不一定覆盖中文；设置窗口和主页面都有大量中文，
        # 默认字体优先使用微软雅黑，避免打包或离屏渲染时中文显示成方块。
        return "Microsoft YaHei"

    def px(self, value):
        # 把基础像素按当前全局缩放转换成实际像素。
        return max(1, round(int(value) * self.global_scale / 100))

    def pt(self, value):
        # Qt 字体使用 point size，单独保留 pt()，避免后续误把字体和像素混在一起。
        return max(1, round(int(value) * self.global_scale / 100))

    def font_pt(self, offset=0):
        """返回跟随字体尺寸和界面缩放后的字号。

        参数：
            offset: 相对基础字号的偏移，例如标题可传 4、辅助文字可传 -1。
        返回：
            经过全局缩放后的 point size。
        副作用：
            无。
        """
        return self.pt(self.font_size + int(offset))

    def tree_px(self, value, tree_scale):
        # 软件树缩放叠加全局缩放：全局负责整体可读性，tree_scale 负责列表密度。
        combined = self.global_scale * self.clamp_tree_scale(tree_scale) / 10000
        return max(1, round(int(value) * combined))

    def tree_pt(self, value, tree_scale):
        combined = self.global_scale * self.clamp_tree_scale(tree_scale) / 10000
        return max(1, round(int(value) * combined))

    def scaled_settings_stylesheet(self):
        # 附加在主题 QSS 后面，覆盖常用设置窗口控件尺寸和字体。
        # 只覆盖尺寸和字体，不写颜色，避免和主题系统抢视觉职责。
        # 主题 QSS 中的 QWidget { font: 10pt } 会匹配所有控件，
        # 这里用类型选择器逐类覆盖，让字体跟随 scale_manager.pt() 缩放。
        font = self._resolved_font()
        return f"""
QDialog {{
    font: {self.font_pt()}pt "{font}", "Microsoft YaHei", "Segoe UI";
}}

QLabel,
QCheckBox,
QRadioButton,
QGroupBox {{
    font: {self.font_pt()}pt "{font}", "Microsoft YaHei", "Segoe UI";
}}

QToolTip {{
    font: {self.font_pt()}pt "{font}", "Microsoft YaHei", "Segoe UI";
}}

#settingsTitleBar {{
    min-height: {self.px(44)}px;
    max-height: {self.px(44)}px;
}}

#settingsWindowTitle {{
    font: {self.font_pt()}pt "{font}", "Microsoft YaHei", "Segoe UI";
    font-weight: bold;
}}

QPushButton {{
    font: {self.font_pt()}pt "{font}", "Microsoft YaHei", "Segoe UI";
    min-height: {self.px(30)}px;
    padding: {self.px(6)}px {self.px(12)}px;
}}

QLineEdit,
QComboBox,
QSpinBox {{
    font: {self.font_pt()}pt "{font}", "Microsoft YaHei", "Segoe UI";
    min-height: {self.px(30)}px;
}}

QLabel#settingsTitle,
QLabel#settingsPageTitle {{
    font: {self.font_pt(4)}pt "{font}", "Microsoft YaHei", "Segoe UI";
    font-weight: bold;
}}

QLabel#settingsSectionTitle {{
    font: {self.font_pt(1)}pt "{font}", "Microsoft YaHei", "Segoe UI";
    font-weight: bold;
}}
"""

    def software_tree_stylesheet(self, tree_scale):
        # 软件树专用尺寸样式。
        # 设置页和未来主窗口软件下载树都可以套这段，保证树的密度调节逻辑一致。
        row_height = self.tree_px(36, tree_scale)
        icon_size = self.tree_px(20, tree_scale)
        font_size = self.tree_pt(self.font_size, tree_scale)
        padding = self.tree_px(6, tree_scale)
        font = self._resolved_font()
        return f"""
QTreeWidget#softwareItemsTree {{
    font: {font_size}pt "{font}", "Microsoft YaHei", "Segoe UI";
    padding: {padding}px;
}}

QTreeWidget#softwareItemsTree::item {{
    min-height: {row_height}px;
    padding: {max(2, padding // 2)}px;
}}
""", row_height, icon_size

    def scaled_main_stylesheet(self):
        # 主窗口里大量控件由 ui_main.py 生成并写死字体/尺寸。
        # 这里用附加 QSS 覆盖最核心的主界面区域，让全局缩放在主窗口也能明显生效。
        font = self._resolved_font()
        menu_button_height = self.px(45)
        icon_button_size = self.px(44)
        top_bar_height = self.px(40)
        bottom_bar_height = self.px(26)
        return f"""
#topBar {{
    min-height: {top_bar_height}px;
    max-height: {top_bar_height}px;
}}

#bottomBar {{
    min-height: {bottom_bar_height}px;
    max-height: {bottom_bar_height}px;
}}

#titleRightInfo,
#creditsLabel,
#labelVersion {{
    font: {self.font_pt(-1)}pt "{font}", "Microsoft YaHei", "Segoe UI";
}}

#leftMenuSubContainer .QPushButton,
#leftMenuSubContainer QPushButton {{
    min-height: {menu_button_height}px;
    max-height: {menu_button_height}px;
    font: {self.font_pt()}pt "{font}", "Microsoft YaHei", "Segoe UI";
}}

#topSettings .QPushButton {{
    min-width: {icon_button_size}px;
    max-width: {icon_button_size}px;
    min-height: {icon_button_size}px;
    max-height: {icon_button_size}px;
}}

#bottomMenu .QPushButton {{
    min-height: {menu_button_height}px;
    max-height: {menu_button_height}px;
    font: {self.font_pt()}pt "{font}", "Microsoft YaHei", "Segoe UI";
}}

#toggleBox {{
    min-height: {menu_button_height}px;
    max-height: {menu_button_height}px;
}}

#toggleButton {{
    font: {self.font_pt()}pt "{font}";
}}

#pagesContainer QPushButton,
#pagesContainer QToolButton,
#pagesContainer QComboBox,
#pagesContainer QLabel,
#topMenus QPushButton,
#contentSettings QPushButton {{
    font: {self.font_pt()}pt "{font}", "Microsoft YaHei", "Segoe UI";
}}

QToolTip {{
    font: {self.font_pt()}pt "{font}", "Microsoft YaHei", "Segoe UI";
}}
"""

    def apply_runtime_settings(self):
        # PyDracula 模板把菜单宽度放在 Settings 静态属性里，动画展开时会读取这些值。
        # 这里按全局缩放更新运行时宽度；颜色和选中样式仍然由主题逻辑控制。
        Settings.MENU_WIDTH = self.px(132)
        Settings.RIGHT_BOX_WIDTH = self.px(240)

    def apply_application_font(self, app, font_family=None):
        # 给整个 QApplication 一个基础字体，能覆盖大部分新写控件。
        # 旧 ui_main.py 里手动设置过字体的控件可能不会完全继承，所以后续还需要逐步接入公共样式。
        # font_family 取值："default" → Segoe UI, "bold" → 微软雅黑加粗（支持中文粗体）, 其他 → 自定义字体名
        if app is None:
            return
        # 如果调用方没传 font_family，用 scale_manager 自己存的值
        if font_family is None:
            font_family = self.font_family
        if font_family == "bold":
            font = QFont("Microsoft YaHei")
            font.setBold(True)
            font.setWeight(QFont.Bold)
        elif font_family and font_family not in ("default", "bold"):
            font = QFont(font_family)
        else:
            font = QFont("Microsoft YaHei")
        font.setPointSize(self.font_pt())
        app.setFont(font)

    def apply_font_family_to_qss(self, stylesheet):
        """将主题模板中固定的界面字体替换为当前全局字体。

        参数：stylesheet 是待应用的 QSS 文本。
        返回值：替换字体族后的 QSS 文本。
        副作用：无。
        调用限制：只替换普通界面字体，不处理代码框等刻意指定的等宽字体。
        """
        font = self._resolved_font()
        return (
            str(stylesheet or "")
            .replace('"Segoe UI Semibold"', f'"{font}"')
            .replace('"Segoe UI"', f'"{font}"')
            .replace('"Microsoft YaHei"', f'"{font}"')
        )

    def apply_main_window(self, main_window):
        # 主窗口缩放的统一入口。
        # 既应用 Qt 全局字体，也把附加 QSS 追加到主窗口样式容器，覆盖 ui_main.py 的固定尺寸。
        if hasattr(main_window, "ui") and hasattr(main_window.ui, "styleSheet"):
            base_stylesheet = getattr(main_window, "current_base_stylesheet", "")
            base_stylesheet = self.apply_font_family_to_qss(base_stylesheet)
            main_window.ui.styleSheet.setStyleSheet(f"{base_stylesheet}\n\n{self.scaled_main_stylesheet()}")

    def apply_tree_widget(self, tree_widget, tree_scale):
        # 把软件树缩放应用到控件属性上。
        # QSS 负责视觉尺寸，setIconSize 和 setIndentation 负责 Qt 树控件内部布局。
        stylesheet, _row_height, icon_size = self.software_tree_stylesheet(tree_scale)
        tree_widget.setStyleSheet(stylesheet)
        tree_widget.setIconSize(QSize(icon_size, icon_size))
        tree_widget.setIndentation(self.tree_px(22, tree_scale))
