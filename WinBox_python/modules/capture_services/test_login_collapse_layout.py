"""登录页依赖折叠布局回归；仅使用离屏控件，不连接设备。"""
import unittest
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtTest import QTest
from modules.test_ui_scaling import test_application
from modules.ui_scale_manager import UiScaleManager
from modules.capture_services.capture_service import CaptureService
from modules.main_pages.base_page_styles import (
    dark_base_page_stylesheet, light_base_page_stylesheet,
)
from modules.main_pages.packet_capture.capture_page_styles import CapturePageStyleManager
from modules.main_pages.packet_capture.openwrt.router_login_page import RouterLoginPage


class _MoveTrace(QObject):
    """记录每次布局移动，捕获同一帧中移动后又回位的闪跳。"""
    def __init__(self, parent):
        super().__init__(parent)
        self.positions = []

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Move:
            self.positions.append(watched.y())
        return False


class LoginCollapseLayoutTests(unittest.TestCase):
    """真实登录页的两个依赖分组应保持上方布局稳定。"""
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def flush_layout(self):
        """排空嵌套布局事件，不等待动画时钟或后台任务。"""
        for _ in range(4):
            self.app.processEvents()

    def test_both_groups_keep_header_stable_through_each_animation_frame(self):
        service = CaptureService()
        page = RouterLoginPage(service, {"remember_password": False})
        try:
            for light in (True, False):
                for level in (100, 150):
                    scale = UiScaleManager(level)
                    scale.publish(page)
                    scale.register_layout_tree(page)
                    scale.apply_bound_metrics(page)
                    page.scale_manager = scale
                    styles = CapturePageStyleManager(page)
                    base = (light_base_page_stylesheet("", scale) if light
                            else dark_base_page_stylesheet(scale))
                    page.setStyleSheet(base + styles._capture_stylesheet(light))
                    page.resize(scale.px(900), scale.px(620))
                    page.show()
                    self.flush_layout()
                    for section in (page.dependencies.card, page.common_tools.card):
                        with self.subTest(light=light, scale=level, title=section.title):
                            section.set_expanded(False, animate=False)
                            self.flush_layout()
                            bar = page.scroll_area.verticalScrollBar()
                            bar.setValue(min(100, bar.maximum()))
                            scroll_before = bar.value()
                            header_y = section.y()
                            trace = _MoveTrace(page)
                            section.installEventFilter(trace)
                            # 暂停真实时钟，逐帧检查，避免慢速绘制跳过故障帧。
                            section._section_anim.setDuration(1000000)
                            for expanded in (True, False):
                                section.set_expanded(expanded)
                                section._section_anim.pause()
                                for progress in range(0, 1000000, 50000):
                                    section._section_anim.setCurrentTime(progress)
                                    self.flush_layout()
                                section.set_expanded(expanded, animate=False)
                                self.flush_layout()
                                self.assertEqual(bar.value(), scroll_before)
                            self.assertTrue(all(y == header_y for y in trace.positions),
                                            trace.positions)
                            section.removeEventFilter(trace)
                            trace.deleteLater()
                            section._section_anim.setDuration(180)
                            section.set_expanded(True, animate=False)
                            self.flush_layout()
        finally:
            page.close()
            page.deleteLater()
            service.deleteLater()
            self.flush_layout()


if __name__ == "__main__":
    unittest.main()
