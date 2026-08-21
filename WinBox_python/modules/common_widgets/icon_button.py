"""跨页面复用的主题图标按钮。

主要作用：创建下载页、更新页和常用设置页共用的 QToolButton，统一尺寸、图标、
tooltip、主题图标和样式对象名。
输入参数：parent 是父控件，icon_path 是 Qt 资源图标路径，tooltip 是悬停提示。
返回值：配置完成的 QToolButton。
副作用：只创建控件并保存 iconPath 属性，不执行点击动作、不修改配置。
调用限制：调用方负责连接 clicked 信号；父控件应提供可选的 light_theme 属性。
"""

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QToolButton

from modules.icon_utils import get_theme_icon


def create_themed_icon_button(parent, icon_path, tooltip):
    """创建跨页面统一样式的图标按钮。"""
    button = QToolButton(parent)
    button.setObjectName("downloadToolButton")
    button.setAttribute(Qt.WA_StyledBackground, True)
    button.setCursor(Qt.PointingHandCursor)
    button.setToolTip(tooltip)
    button.setProperty("iconPath", icon_path)
    button.setIcon(get_theme_icon(icon_path, getattr(parent, "light_theme", False)))
    button.setIconSize(QSize(18, 18))
    return button
