"""目标树整列序号、主题箭头及原生命中区域的像素回归。"""

import os
import unittest
from dataclasses import replace
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QSignalBlocker, Qt
from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QApplication, QHeaderView, QStyle, QStyleOptionViewItem
from modules import resources_rc  # noqa: F401
from modules.crack_services.models import CrackTarget, TargetGroup
from ..capture_page_styles import CapturePageStyleManager
from ..openwrt.privacy_header_view import EYE_MARGIN, EYE_SIZE
from .crack_target_table import CrackTargetTable, _STATUS_TEXT


class TargetTreeGeometryTests(unittest.TestCase):
    """只构造合成目标树，不启动服务或访问用户配置。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Windows 的 offscreen 插件不枚举系统字体，显式载入应用默认字体。
        if not QFontDatabase.families():
            font = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "msyh.ttc")
            if QFontDatabase.addApplicationFont(font) < 0:
                raise unittest.SkipTest("Application font unavailable for pixel assertions")

    def setUp(self):
        self.tree = CrackTargetTable()
        self.tree.setFont(QFont("Microsoft YaHei", 10))
        self.tree.resize(1000, 320)
        self.targets = (CrackTarget(target_id="root", hash_file="root", selected=False),
                        CrackTarget(target_id="leaf", hash_file="leaf", group_id="g", selected=False))
        self.groups = (TargetGroup("g", "Folder name across the sequence and status columns"),)
        self.tree.set_targets(self.targets, groups=self.groups)
        self.styles = CapturePageStyleManager(SimpleNamespace(scale_manager=None))
        self.tree.show()
        self.app.processEvents()

    def tearDown(self):
        self.tree.close()
        self.tree.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def theme(self, light):
        self.tree.setStyleSheet(self.styles._capture_stylesheet(light))
        self.tree.set_light_theme(light)
        self.app.processEvents()

    def text_pixels(self, item):
        """对比清空文字前后的实际画布，返回文字像素范围。"""
        tree = self.tree
        text = item.text(0)
        before = tree.viewport().grab().toImage()
        with QSignalBlocker(tree):
            item.setText(0, "")
            after = tree.viewport().grab().toImage()
            item.setText(0, text)
        ratio = before.devicePixelRatio()
        rect = tree.visualItemRect(item)
        left = tree.header().sectionViewportPosition(0)
        right = left + tree.header().sectionSize(0)
        pixels = [(x / ratio, y / ratio)
                  for y in range(round(rect.top() * ratio), round((rect.bottom() + 1) * ratio))
                  for x in range(max(0, round(left * ratio)), min(before.width(), round(right * ratio)))
                  if before.pixelColor(x, y) != after.pixelColor(x, y)]
        self.assertTrue(pixels, text)
        return min(x for x, y in pixels), max(x for x, y in pixels), len(pixels)

    def test_sequence_pixels_center_on_full_header_for_root_and_grouped_leaf(self):
        tree = self.tree
        self.assertEqual([tree.columnWidth(i) for i in (0, 1, 2, 4)], [52, 112, 150, 150])
        self.assertEqual(tree.columnCount(), 7)
        for light in (False, True):
            self.theme(light)
            for width in (52, 64, 100):
                tree.setColumnWidth(0, width)
                for identity in ("root", "leaf"):
                    item = tree._items[identity]
                    for text in ("1", "88", "123"):
                        item.setText(0, text)
                        left, right, count = self.text_pixels(item)
                        center = tree.header().sectionViewportPosition(0) + width / 2
                        self.assertAlmostEqual((left + right) / 2, center, delta=2,
                                               msg=(light, width, identity, text, left, right))
                        self.assertGreaterEqual(right - left, tree.fontMetrics().horizontalAdvance(text) - 5)
                        self.assertGreater(count, 4)

    def test_sequence_center_and_background_remain_full_width_when_active_or_selected(self):
        tree = self.tree
        for light in (False, True):
            self.theme(light)
            for active in (False, True):
                tree.set_targets(tuple(replace(t, status="running") for t in self.targets),
                                 busy=active, groups=self.groups)
                for identity in ("root", "leaf"):
                    item = tree._items[identity]
                    item.setSelected(True)
                    item.setText(0, "88")
                    left, right, _ = self.text_pixels(item)
                    self.assertAlmostEqual((left + right) / 2, tree.columnWidth(0) / 2, delta=2)
                    image = tree.viewport().grab().toImage()
                    ratio = image.devicePixelRatio()
                    y = tree.visualItemRect(item).top() + 2
                    expected = (tree._active_palette.palette().color(QPalette.Window) if active else
                                tree.palette().color(QPalette.Highlight))
                    for x in range(tree.viewport().width()):
                        if item.parent() and x == tree.header().sectionViewportPosition(1) + 7:
                            # 组内状态列的连接线是有意绘制的，不是背景断层。
                            continue
                        self.assertEqual(image.pixelColor(round(x * ratio), round(y * ratio)), expected,
                                         (light, active, identity, x))

    def test_status_text_fits_with_checkbox_and_guide_after_font_changes(self):
        tree = self.tree
        for light in (False, True):
            self.theme(light)
            for points in (10, 18):
                tree.setFont(QFont("Microsoft YaHei", points))
                self.app.processEvents()
                for identity in ("root", "leaf"):
                    item = tree._items[identity]
                    for text in _STATUS_TEXT.values():
                        with QSignalBlocker(tree):
                            item.setText(1, text)
                        index = tree.indexFromItem(item, 1)
                        option = QStyleOptionViewItem()
                        option.initFrom(tree)
                        option.rect = tree.visualRect(index)
                        tree.itemDelegate().initStyleOption(option, index)
                        text_rect = tree.style().subElementRect(QStyle.SE_ItemViewItemText, option, tree)
                        self.assertGreaterEqual(text_rect.width(), QFontMetrics(option.font).horizontalAdvance(text),
                                                (light, points, identity, text))
                tree.setColumnWidth(1, 20)
                self.assertGreaterEqual(tree.columnWidth(1), tree._status_minimum_width)
                tree.setColumnWidth(1, 250)
                tree.setFont(QFont("Microsoft YaHei", 10))
                self.assertEqual(tree.columnWidth(1), 250)

    def test_mac_width_fits_full_address_and_stays_fixed(self):
        from modules.main_pages.base_page_styles import dark_base_page_stylesheet, light_base_page_stylesheet
        tree = self.tree
        changes = []
        tree.checkedChanged.connect(lambda *args: changes.append(args))
        widths = []
        for light in (False, True):
            self.theme(light)
            for scale in (1, 1.25, 1.5, 1):
                font = QFont("Microsoft YaHei")
                font.setPointSizeF(10 * scale)
                tree.setFont(font)
                self.styles.page.scale_manager = SimpleNamespace(
                    font_pt=lambda offset=0: (10 + offset) * scale,
                    px=lambda value: round(value * scale), _resolved_font=lambda: "Microsoft YaHei")
                base = (light_base_page_stylesheet("", self.styles.page.scale_manager) if light else
                        dark_base_page_stylesheet(self.styles.page.scale_manager))
                tree.setStyleSheet(base + self.styles._capture_stylesheet(light))
                self.app.processEvents()
                width = tree.columnWidth(3)
                self.assertLess(width, 400 * scale)
                widths.append((light, scale, width))
                self.assertEqual(tree.header().sectionResizeMode(3), QHeaderView.Fixed)
                self.assertGreaterEqual(width, tree.header().sectionSizeHint(3) + 2 * (EYE_SIZE + EYE_MARGIN))
                samples = ["AA:BB:CC:DD:EE:FF", *(':'.join([digit * 2] * 6) for digit in "0123456789ABCDEF")]
                for active in (False, True):
                    for sample in samples:
                        tree.set_targets(tuple(replace(t, bssid=sample, status="running") for t in self.targets),
                                         busy=active, groups=self.groups)
                        for identity in ("root", "leaf"):
                            item = tree._items[identity]
                            item.setSelected(True)
                            index = tree.indexFromItem(item, 3)
                            option = QStyleOptionViewItem()
                            tree.initViewItemOption(option)
                            option.rect = tree.visualRect(index)
                            tree.itemDelegate().initStyleOption(option, index)
                            widget = option.widget or tree
                            text_rect = widget.style().subElementRect(QStyle.SE_ItemViewItemText, option, widget)
                            metrics = QFontMetrics(option.font)
                            self.assertGreaterEqual(text_rect.width(), metrics.horizontalAdvance(sample) + 6,
                                                    (light, scale, active, identity, sample, width))
                    tree._sort_clicked(1)
                    for masked in (True, False):
                        before = [tree.columnWidth(i) for i in range(tree.columnCount())]
                        tree._on_eye_clicked(3)
                        self.assertEqual(tree.mask_state()["mask_bssid_column"], masked)
                        self.assertEqual([tree.columnWidth(i) for i in range(tree.columnCount())], before)
                        self.assertEqual(tree.columnWidth(3), width)
                        self.assertEqual(set(tree.selected_target_ids()), {"root", "leaf"})
                for window_width in (1100, 1800):
                    tree.resize(window_width, 320)
                    self.app.processEvents()
                    self.assertEqual(tree.columnWidth(3), width)
                for preference in (20, 800):
                    tree.setColumnWidth(2, 230)
                    tree.setColumnWidth(3, preference)
                    self.assertEqual(tree.columnWidth(3), width)
                    self.assertEqual(tree.columnWidth(2), 230)
                    self.assertEqual(tree.header().sectionResizeMode(2), QHeaderView.Interactive)
                edge = QPoint(tree.header().sectionViewportPosition(3) + width - 1, tree.header().height() // 2)
                QTest.mousePress(tree.header().viewport(), Qt.LeftButton, Qt.NoModifier, edge)
                QTest.mouseMove(tree.header().viewport(), edge + QPoint(60, 0))
                QTest.mouseRelease(tree.header().viewport(), Qt.LeftButton, Qt.NoModifier, edge + QPoint(60, 0))
                self.assertEqual(tree.columnWidth(3), width)
        self.assertFalse(changes)
        print("MAC widths (light, scale, pixels):", widths)

    def test_branch_contrast_gap_both_states_and_native_mouse_keyboard(self):
        tree = self.tree
        group = tree._items["g"]
        changes, expansions = [], []
        tree.checkedChanged.connect(lambda *args: changes.append(args))
        tree.groupExpanded.connect(lambda *args: expansions.append(args))
        for light in (False, True):
            self.theme(light)
            for expanded in (False, True):
                group.setExpanded(expanded)
                tree.clearSelection()
                tree.setCurrentItem(None)
                self.app.processEvents()
                rect = tree.visualRect(tree.indexFromItem(group, 0))
                image = tree.viewport().grab().toImage()
                ratio = image.devicePixelRatio()
                background = image.pixelColor(0, round((rect.top() + 2) * ratio))
                pixels = [(x / ratio, image.pixelColor(x, y))
                          for y in range(round((rect.center().y() - 5) * ratio),
                                         round((rect.center().y() + 6) * ratio))
                          for x in range(round(tree.group_arrow_rect(tree.indexFromItem(group)).left() * ratio),
                                         round((tree.group_arrow_rect(tree.indexFromItem(group)).right() + 1) * ratio))
                          if image.pixelColor(x, y) != background]
                self.assertTrue(pixels, (light, expanded))
                contrast = max(abs(color.lightness() - background.lightness()) for x, color in pixels)
                self.assertGreater(contrast, 100, (light, expanded, contrast))
                check = tree.checkbox_paint.indicator_rect(tree.indexFromItem(group, 0))
                gap = min(x for x, color in pixels) - check.right() - 1
                self.assertGreaterEqual(gap, 0)
                # 分数缩放的原生箭头栅格化允许一个物理像素的边缘取整。
                self.assertLessEqual(gap, 12 + 1 / ratio, (light, expanded, gap))
                arrow = tree.group_arrow_rect(tree.indexFromItem(group)).center()
                QTest.mousePress(tree.viewport(), Qt.LeftButton, Qt.NoModifier, arrow)
                self.assertFalse(tree.checkbox_paint.active)
                QTest.mouseRelease(tree.viewport(), Qt.LeftButton, Qt.NoModifier, arrow)
                self.assertEqual(group.isExpanded(), not expanded)
                self.assertFalse(changes)
                self.assertEqual(expansions[-1], ("g", not expanded))
            tree.setCurrentItem(group)
            group.setExpanded(False)
            QTest.keyClick(tree, Qt.Key_Right)
            self.assertTrue(group.isExpanded())
            QTest.keyClick(tree, Qt.Key_Left)
            self.assertFalse(group.isExpanded())

    def test_group_and_status_checkboxes_keep_native_paint_hit_and_children(self):
        tree = self.tree
        group = tree._items["g"]
        leaf = tree._items["leaf"]
        changes = []
        tree.checkedChanged.connect(lambda *args: changes.append(args))
        for light in (False, True):
            self.theme(light)
            group.setExpanded(True)
            for item, column in ((group, 0), (leaf, 1)):
                index = tree.indexFromItem(item, column)
                rect = tree.checkbox_paint.indicator_rect(index)
                before = tree.viewport().grab(rect).toImage()
                checked = item.checkState(column)
                QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
                after = tree.viewport().grab(rect).toImage()
                self.assertNotEqual(before, after)
                self.assertNotEqual(item.checkState(column), checked)
                self.assertTrue(group.isExpanded())
                self.assertFalse(tree.checkbox_paint.active)
                self.assertEqual(changes[-1], ("leaf", leaf.checkState(1) == Qt.Checked))
                if item is group:
                    self.assertEqual(leaf.checkState(1), group.checkState(0))
            self.assertIsNone(leaf.data(0, Qt.CheckStateRole))
            self.assertTrue(group.isFirstColumnSpanned())

    def test_new_group_immediate_checkbox_and_external_drop_both_expansion_states(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtCore import QMimeData, QUrl, QPointF
        from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
        tree = self.tree
        received = []
        tree.filesDropped.connect(received.append)
        with tempfile.TemporaryDirectory() as directory:
            nested = Path(directory) / "nested"
            nested.mkdir()
            (nested / "mixed.22000").write_bytes(b"fixture")
            (nested / "ignored.txt").write_bytes(b"unknown")
            for light in (False, True):
                self.theme(light)
                new = TargetGroup("new", "Fresh folder " * 30)
                target = CrackTarget(target_id="new-leaf", hash_file="new", group_id="new")
                tree.set_targets((*self.targets, target), groups=(*self.groups, new))
                group = tree._items["new"]
                index = tree.indexFromItem(group)
                check = tree.checkbox_paint.indicator_rect(index)
                before = tree.viewport().grab(check).toImage()
                QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, check.center())
                self.assertEqual(group.checkState(0), Qt.Checked)
                self.assertNotEqual(before, tree.viewport().grab(check).toImage())
                self.assertTrue(group.isExpanded())
                self.assertGreater(tree.group_arrow_rect(index).left(), check.right())
                name = group.text(0)
                for expanded in (False, True):
                    group.setExpanded(expanded)
                    point = tree.visualRect(index).center()
                    mime = QMimeData()
                    mime.setUrls([QUrl.fromLocalFile(directory)])
                    for event in (QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier),
                                  QDragMoveEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier),
                                  QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)):
                        QApplication.sendEvent(tree.viewport(), event)
                        self.assertTrue(event.isAccepted(), (light, expanded, type(event)))
                    self.assertEqual(tuple(map(Path, received[-1])), (Path(directory),))
                    self.assertEqual(group.text(0), name)
                tree.set_targets(self.targets, groups=self.groups)

    def test_delete_and_password_selection_do_not_change_checkboxes(self):
        tree = self.tree
        targets = (replace(self.targets[0], status="cracked", selected=True), self.targets[1])
        tree.set_targets(targets, groups=self.groups)
        requested = []
        tree.deleteRequested.connect(requested.append)
        tree._select_password_status(False)
        self.assertEqual(tree.selected_target_ids(), ("leaf",))
        self.assertEqual(tree._items["root"].checkState(1), Qt.Checked)
        self.assertEqual(tree._items["leaf"].checkState(1), Qt.Unchecked)
        QTest.keyClick(tree, Qt.Key_Delete)
        self.assertEqual(requested, [("leaf",)])
        group_requests = []
        tree.groupDeleteRequested.connect(lambda *args: group_requests.append(args))
        tree._items["g"].setSelected(True)
        QTest.keyClick(tree, Qt.Key_Delete)
        self.assertEqual(requested, [("leaf",)])
        self.assertEqual(group_requests, [(("g",), ("leaf",))])
        tree.set_targets(targets, busy=True, groups=self.groups)
        QTest.keyClick(tree, Qt.Key_Delete)
        self.assertEqual(len(requested), 1)
        self.assertEqual(len(group_requests), 1)

    def test_horizontal_scroll_uses_section_position_and_never_overpaints_status(self):
        tree = self.tree
        tree.resize(500, 320)
        tree.setColumnWidth(0, 100)
        tree.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        for light in (False, True):
            self.theme(light)
            tree.horizontalScrollBar().setValue(20)
            self.app.processEvents()
            self.assertEqual(tree.header().sectionViewportPosition(0), -20)
            item = tree._items["leaf"]
            item.setText(0, "123")
            left, right, _ = self.text_pixels(item)
            self.assertAlmostEqual((left + right) / 2, 30, delta=2)
            status_rect = tree.visualRect(tree.indexFromItem(item, 1))
            before = tree.viewport().grab(status_rect).toImage()
            item.setText(0, "12345678901234567890")
            after = tree.viewport().grab(status_rect).toImage()
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
