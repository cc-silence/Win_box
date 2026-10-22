"""设置子页按需导入，避免首次打开设置加载所有编辑器。"""

def build_software_items_page(window):
    """在相应分类首次使用时加载原有构建或恢复入口。"""
    from .software_items_page import build_software_items_page as factory
    return factory(window)


def build_quick_settings_page(window):
    """在相应分类首次使用时加载原有构建或恢复入口。"""
    from .quick_settings_page import build_quick_settings_page as factory
    return factory(window)


def restore_quick_settings(window, snapshot):
    """在相应分类首次使用时加载原有构建或恢复入口。"""
    from .quick_settings_page import restore_quick_settings as factory
    return factory(window, snapshot)


def restore_command_items(window, snapshot):
    """在相应分类首次使用时加载原有构建或恢复入口。"""
    from .command_items_page import restore_command_items as factory
    return factory(window, snapshot)


def build_shortcut_command_page(window):
    """在相应分类首次使用时加载原有构建或恢复入口。"""
    from .shortcut_command_page import build_shortcut_command_page as factory
    return factory(window)


def restore_shortcut_files(window, snapshot):
    """在相应分类首次使用时加载原有构建或恢复入口。"""
    from .shortcut_files_page import restore_shortcut_files as factory
    return factory(window, snapshot)


def build_app_update_page(window):
    """在相应分类首次使用时加载原有构建或恢复入口。"""
    from .app_update_page import build_app_update_page as factory
    return factory(window)


def build_proxy_page(window):
    """首次打开分类时构建对应表单。"""
    from .proxy_settings_page import build_proxy_page as factory
    return factory(window)


def build_download_page(window):
    """首次打开分类时构建对应表单。"""
    from .download_settings_page import build_download_page as factory
    return factory(window)


def build_update_page(window):
    """首次打开分类时构建对应表单。"""
    from .update_settings_page import build_update_page as factory
    return factory(window)


