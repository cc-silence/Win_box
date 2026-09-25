"""主窗口回车不触发关闭；输入提交、真正弹窗和显式关闭保留原行为。"""
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit
import test_visual_shell as visual_fixtures
from modules.common_widgets.common_dialogs import ConfirmDialog
from modules.main_pages.packet_capture.crack.group_dialog import GroupNameDialog


class MainWindowKeyboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        visual_fixtures.VisualShellTests.setUpClass()

    def setUp(self):
        self.fixture = visual_fixtures.VisualShellTests()
        self.fixture.setUp()
        self.window = self.fixture.window

    def tearDown(self):
        self.fixture.tearDown()
        self.fixture.doCleanups()

    def test_return_enter_escape_never_close_main_or_choose_default(self):
        w = self.window
        self.assertFalse(w.close_btn.autoDefault())
        self.assertFalse(w.close_btn.isDefault())
        with patch.object(w, "close") as close:
            for control in (w, w.page.crack_tab.work_page.targets, w.close_btn):
                control.setFocus()
                self.fixture.app.processEvents()
                for key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
                    QTest.keyClick(control, key)
            close.assert_not_called()

    def test_line_edit_return_still_emits_without_closing(self):
        edit = QLineEdit(self.window)
        edit.setText("synthetic")
        edit.show()
        edit.setFocus()
        returned = []
        edit.returnPressed.connect(lambda: returned.append(True))
        with patch.object(self.window, "close") as close:
            for key in (Qt.Key_Return, Qt.Key_Enter):
                QTest.keyClick(edit, key)
            self.assertEqual(len(returned), 2)
            close.assert_not_called()
        edit.deleteLater()

    def test_explicit_close_and_child_dialog_keyboard_preserved(self):
        with patch.object(self.window, "close") as close:
            QTest.mouseClick(self.window.close_btn, Qt.LeftButton)
            close.assert_called_once()
        dialog = ConfirmDialog("synthetic", "synthetic", self.window)
        dialog.show()
        self.fixture.app.processEvents()
        self.assertFalse(dialog.close_btn.autoDefault())
        dialog.yes_button.setFocus()
        QTest.keyClick(dialog.yes_button, Qt.Key_Space)
        self.assertEqual(dialog.result(), dialog.Accepted)
        dialog.deleteLater()
        editor = GroupNameDialog("synthetic", self.window)
        editor.show()
        self.fixture.app.processEvents()
        QTest.keyClick(editor.edit, Qt.Key_Return)
        self.assertEqual(editor.result(), editor.Accepted)
        editor.deleteLater()


if __name__ == "__main__":
    unittest.main()
