"""系统清理的导航和页面生命周期；主窗口仅委托，不承担清理职责。"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QColor
from PySide6.QtWidgets import QPushButton
from modules.app_settings import is_light_theme
from modules.config_manager import BASE_DIR

class CleanupFeature:
    """延迟创建清理页面，任务期间阻止回收；退出先取消，再等待后台收尾。"""
    def __init__(self, window):
        self.window = window
        self.page = None
        self._shutdown_callback = None
        ui = window.ui
        self.button = QPushButton(ui.topMenu)
        self.button.setObjectName("btn_system_cleanup")
        self.button.setMinimumSize(0, 45)
        self.button.setProperty("_menuText", "系统清理")
        self.button.setProperty("_sidebarDarkIconColor", QColor("#E6E6E6"))
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setIcon(QIcon())
        ui.btn_system_cleanup = self.button
        ui.verticalLayout_8.addWidget(self.button)
        window._sidebar_icon_specs["btn_system_cleanup"] = (str(BASE_DIR / "images" / "icons" / "broom_5182.png"), 18)
        self.button.clicked.connect(self.open)

    @property
    def active(self):
        return bool(self.page is not None and self.page.controller.active)

    def open(self):
        """只构造轻量页面，点击开始扫描后才读取规则和文件目录。"""
        window = self.window
        if self.page is None:
            from modules.main_pages.system_cleanup_page import SystemCleanupPage
            from modules.cleanup_services.controller import CleanupController
            self.page = SystemCleanupPage(window.ui.pagesContainer, scale_manager=window.scale_manager,
                                          light_theme=is_light_theme(window.current_theme_name),
                                          controller=CleanupController(download_busy=self._download_busy))
            self.page.controller.setParent(self.page)
            self.page.controller.activityChanged.connect(self._activity_changed)
            self.page.controller.finished.connect(self._finished)
            window.ui.stackedWidget.addWidget(self.page)
        if not window._prepare_page_switch(self.page):
            return
        if window.settings_page:
            window.settings_page.clear_category_selection()
        from modules.ui_functions import UIFunctions
        UIFunctions.fade_switch_stack(window.ui.stackedWidget, self.page)
        self.refresh_theme()
        window._update_sidebar_selection(self.button)

    def _download_busy(self):
        """只读后台下载服务的活跃状态，不创建页面或启动引擎。"""
        service = getattr(self.window, "download_service", None)
        return bool(service is not None and service.active_tasks)

    def _activity_changed(self):
        if self.window.runtime:
            self.window.runtime.notify_activity_changed()

    def _finished(self, _):
        if self._shutdown_callback is not None:
            callback, self._shutdown_callback = self._shutdown_callback, None
            callback()

    def refresh_theme(self, force=False):
        if self.page is not None and (force or self.page.isVisible()):
            self.page.set_light_theme(is_light_theme(self.window.current_theme_name), force=force)

    def refresh_scale(self):
        self.button.setMinimumHeight(self.window.scale_manager.nav_row_height())
        if self.page:
            self.page.scale_manager = self.window.scale_manager
            self.page.apply_scale()

    def can_release(self):
        return bool(self.page is not None and not self.active
                    and self.window.ui.stackedWidget.currentWidget() is not self.page
                    and self.window._settings_return_page is not self.page)

    def release(self):
        if not self.can_release():
            return
        self.dispose()

    def shutdown(self, callback):
        """运行任务时请求取消，回调只在工作线程真实结束之后执行。"""
        if self.active:
            self._shutdown_callback = callback
            self.page.controller.cancel()

    def dispose(self):
        if self.page is None:
            return
        if self.active:
            raise RuntimeError("系统清理尚未结束，不能释放页面")
        self.page.controller.dispose()
        self.window.ui.stackedWidget.removeWidget(self.page)
        self.page.deleteLater()
        self.page = None
