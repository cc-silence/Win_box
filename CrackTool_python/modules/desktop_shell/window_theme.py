"""独立主窗口主题：外壳不再继承设置页面的通用布局规则。"""
from modules.config_manager import THEMES_DIR
from modules.dialog_theme import (_read_stylesheet_text, theme_stylesheet_text,
    replace_light_theme_qss_icons, combo_popup_stylesheet, spin_box_stylesheet)


def window_stylesheet(config, light, scale):
    """组合原有基础控件和专属标题栏；业务页与弹窗分别维护各自样式。"""
    name = "light.qss" if light else "dark.qss"
    theme = theme_stylesheet_text(config, name)
    shell = _read_stylesheet_text(THEMES_DIR / ("crack_shell_light.qss" if light else "crack_shell_dark.qss"))
    stylesheet = "\n".join((theme, shell, combo_popup_stylesheet(light), spin_box_stylesheet(light)))
    if light:
        stylesheet = replace_light_theme_qss_icons(stylesheet)
    font = scale._resolved_font()
    typography = f'QWidget {{ font: {scale.font_pt()}pt "{font}"; }}'
    return typography + "\n" + scale.scale_stylesheet(stylesheet) + (
        "\nQFrame#settingsTitleBar { border-bottom: 1px solid " + ("#e5e7eb" if light else "#303741") + "; }")
