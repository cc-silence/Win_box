"""把现有设置窗口内容嵌入主窗口堆栈的适配控件。

主要作用：复用 SettingsWindow 已验证的配置加载、保存、取消恢复和主题预览逻辑，
只把其内容 frame 作为普通 QWidget 页面放入主窗口 stackedWidget。
输入参数：parent 是主窗口。
返回值：SettingsPageHost 控件；settings_window 属性保留原设置状态控制器。
副作用：创建一个隐藏的 SettingsWindow 作为配置状态宿主，并把其内容 frame 重新挂载到当前页面。
调用限制：当前是过渡适配层，SettingsWindow 本身不应再调用 show()/exec()；页面底部确定/取消按钮仍由原设置窗口逻辑处理。
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from modules.settings_window import SettingsWindow


# 嵌入主窗口后不保留独立弹窗描边，但仍要保留设置页容器圆角，
# 否则左侧导航列和右侧页脚都会在主窗口中变成生硬的直角。
_EMBEDDED_FRAME_STYLE_OVERRIDE = """
QFrame#settingsWindowFrame {
    border: none;
    border-radius: 8px;
}
"""


class SettingsPageHost(QWidget):
    """主窗口中的嵌入式设置页面。"""

    def __init__(self, main_window, parent=None):
        super().__init__(parent or main_window)
        self.setObjectName("settingsPageHost")
        self.setAttribute(Qt.WA_StyledBackground, True)

        self.settings_window = SettingsWindow(main_window, embedded=True)
        # 控制窗口仍以主窗口为 Qt 父级；嵌入页被模式切换替换时也必须释放它。
        self.destroyed.connect(self.settings_window.deleteLater)
        self.settings_window.title_bar.hide()
        self.settings_window.size_grip.hide()

        frame = self.settings_window.window_frame
        self.settings_window.root_layout.removeWidget(frame)
        frame.setParent(self)
        frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._frame = frame
        self._applied_frame_stylesheet = None
        self._sync_frame_style()
        frame.show()

        self.settings_window.themeChanged.connect(self._sync_frame_style)
        self.settings_window.uiAppearanceChanged.connect(self._sync_frame_style)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(frame)

    def _sync_frame_style(self, *args):
        """同步主题并移除嵌入页不需要的独立窗口外框。

        参数 args 兼容主题和缩放信号携带的参数。
        返回值：无。
        副作用：主题文本变化时才会给嵌入 frame 设置 QSS；相同文本会直接返回。
        调用限制：不能省略缓存判断。重复 setStyleSheet 会 polish 整个设置页，导致每次
        打开设置都重新绘制大量隐藏控件和软件树。
        """

        dialog_stylesheet = (
            getattr(self.settings_window, "_active_settings_stylesheet", "")
            or self.settings_window.styleSheet()
        )
        self._frame._winbox_dialog_stylesheet = dialog_stylesheet
        stylesheet = dialog_stylesheet + _EMBEDDED_FRAME_STYLE_OVERRIDE
        if stylesheet == self._applied_frame_stylesheet:
            return
        self._frame.setStyleSheet(stylesheet)
        self._applied_frame_stylesheet = stylesheet

    def restore_selected_category(self):
        """恢复设置页本次运行中最后打开的分类及其左侧选中态。

        参数：无。
        返回值：无。
        副作用：只修改嵌入设置页的可见分类和按钮选中态，不读写配置文件。
        """
        self.settings_window.restore_selected_category()

    def clear_category_selection(self):
        """离开设置主页面时清除左侧分类按钮的 checked 状态。

        参数：无。
        返回值：无。
        副作用：只修改设置分类按钮显示状态，不修改当前配置和设置页面内部索引。
        """
        for button in self.settings_window.category_buttons:
            button.setChecked(False)
