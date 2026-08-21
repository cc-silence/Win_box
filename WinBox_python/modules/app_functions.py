# ///////////////////////////////////////////////////////////////
#
# 作者：WANDERSON M.PIMENTA
# 项目使用 Qt Designer 和 PySide6 制作
# V: 1.0.0
#
# 只要在 Python 脚本中保留相应署名，本项目可自由用于任何用途。
# 可视化界面（GUI）中的任何信息都可以修改，
# 不会产生额外限制。
#
# 如果要将产品用于商业用途，需要注意 Qt 许可证限制，
# 建议到官方网站阅读相关说明：
# https://doc.qt.io/qtforpython/licenses.html
#
# ///////////////////////////////////////////////////////////////

# 主文件
# ///////////////////////////////////////////////////////////////
from modules.app_settings import Settings
from modules.app_settings import is_light_theme

# 可访问主窗口控件
# ///////////////////////////////////////////////////////////////
class AppFunctions:
    def setThemeHack(self):
        is_light = is_light_theme(self.current_theme_name)

        if is_light:
            # 侧栏选中背景和文字颜色由主题 QSS 的 sidebarSelected 属性统一绘制。
            Settings.BTN_RIGHT_BOX_COLOR = "background-color: #F0F2F5;"
            Settings.MENU_SELECTED_STYLESHEET = """
            color: #155B91;
            """
        else:
            # 侧栏选中背景和文字颜色由主题 QSS 的 sidebarSelected 属性统一绘制。
            Settings.BTN_RIGHT_BOX_COLOR = "background-color: #495474;"
            Settings.MENU_SELECTED_STYLESHEET = """
            color: #F1F3F5;
            """
