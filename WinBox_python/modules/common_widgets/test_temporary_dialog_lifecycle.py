"""公共编辑器临时菜单、输入弹窗和倒计时对象的定向生命周期回归。"""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget
from shiboken6 import isValid

from modules.common_widgets.common_dialogs import exec_confirm_with_countdown
from modules.common_widgets.frameless_dialog import FramelessDialog
from modules.common_widgets.path_list_editor import PathListEditor
from modules.common_widgets.rename_rule_editor import RenameRuleEditor
from modules.dialog_theme import create_themed_menu


class TemporaryDialogTests(unittest.TestCase):
    """单次事件回调模拟用户操作；不打开系统文件选择器，不依赖倒计时等待。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = QWidget()

    def flush(self):
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def tearDown(self):
        self.owner.deleteLater()
        self.flush()

    def test_editor_menus_release_actions_and_connections_after_exec(self):
        editors = (
            (PathListEditor(self.owner), "modules.common_widgets.path_list_editor", "_open_add_menu"),
            (RenameRuleEditor(self.owner), "modules.common_widgets.rename_rule_editor", "_show_token_menu"),
        )
        for editor, module_name, method in editors:
            created = []

            def menu_factory(parent, light):
                menu = create_themed_menu(parent, light)
                created.append(menu)
                QTimer.singleShot(0, menu.close)
                return menu

            with patch(module_name + ".create_themed_menu", side_effect=menu_factory):
                for _ in range(20):
                    if method == "_show_token_menu":
                        getattr(editor, method)(QPoint())
                    else:
                        getattr(editor, method)()
                    self.flush()
                    self.assertEqual(editor.findChildren(QMenu), [])
            self.assertTrue(all(not isValid(menu) for menu in created))

    def test_menu_exception_also_releases_owned_menu(self):
        editor = PathListEditor(self.owner)
        menu = create_themed_menu(editor, False)
        with patch("modules.common_widgets.path_list_editor.create_themed_menu", return_value=menu):
            with patch.object(menu, "exec", side_effect=RuntimeError("test")):
                with self.assertRaisesRegex(RuntimeError, "test"):
                    editor._open_add_menu()
        self.flush()
        self.assertFalse(isValid(menu))

    def test_rename_confirm_cancel_and_empty_result_release_input(self):
        class InputDialog(FramelessDialog):
            """注入小型实际输入弹窗，保留确认后读取 result_text 的使用方式。"""

            next_result = "new.dll"
            accepted_result = True

            def __init__(self, title, prompt, parent, **kwargs):
                super().__init__(title, parent)
                self.result_text = self.next_result
                self.input = QLineEdit(self.result_text, self)
                self.content_layout.addWidget(self.input)
                QTimer.singleShot(0, self.accept if self.accepted_result else self.reject)

        editor = RenameRuleEditor(self.owner, text_input_dialog_cls=InputDialog)
        with patch("modules.common_widgets.rename_rule_editor.QFileDialog.getOpenFileName", return_value=("C:/old.dll", "")):
            for result, accepted in (("new.dll", True), ("ignored.dll", False), ("", True)) * 10:
                InputDialog.next_result = result
                InputDialog.accepted_result = accepted
                editor._add_rule()
                self.flush()
                self.assertEqual(editor.findChildren(InputDialog), [])
        self.assertEqual(editor.get_rules(), [{"source": "C:\\old.dll", "name": "new.dll"}] * 10)

    def test_countdown_reopen_restores_button_and_releases_timer(self):
        dialog = QDialog(self.owner)
        layout = QVBoxLayout(dialog)
        dialog.yes_button = QPushButton("Yes", dialog)
        layout.addWidget(dialog.yes_button)
        dialog._accept = dialog.accept
        for accept in (False, True) * 10:
            QTimer.singleShot(0, dialog.accept if accept else dialog.reject)
            result = exec_confirm_with_countdown(dialog, seconds=10)
            self.assertEqual(result, QDialog.Accepted if accept else QDialog.Rejected)
            self.assertEqual(dialog.yes_button.text(), "Yes")
            self.flush()
            self.assertEqual(dialog.findChildren(QTimer), [])
            self.assertTrue(isValid(dialog))

    def test_countdown_timeout_actions_and_exception_cleanup(self):
        dialog = QDialog(self.owner)
        dialog.yes_button = QPushButton("Yes", dialog)
        dialog._accept = dialog.accept

        def emit_timeout():
            dialog.findChild(QTimer).timeout.emit()

        for action, expected in (("yes", QDialog.Accepted), ("no", QDialog.Rejected)):
            QTimer.singleShot(0, emit_timeout)
            self.assertEqual(exec_confirm_with_countdown(dialog, seconds=1, timeout_action=action), expected)
            self.flush()
            self.assertEqual(dialog.findChildren(QTimer), [])
            self.assertEqual(dialog.yes_button.text(), "Yes")
        with patch.object(dialog, "exec", side_effect=RuntimeError("test")):
            with self.assertRaisesRegex(RuntimeError, "test"):
                exec_confirm_with_countdown(dialog, seconds=10)
        self.flush()
        self.assertEqual(dialog.findChildren(QTimer), [])

    def test_plain_frameless_dialog_remains_reusable_after_modal_exec(self):
        dialog = FramelessDialog("Reusable", self.owner)
        for action, expected in ((dialog.accept, QDialog.Accepted), (dialog.reject, QDialog.Rejected)) * 5:
            QTimer.singleShot(0, action)
            self.assertEqual(dialog.exec(), expected)
            self.flush()
            self.assertTrue(isValid(dialog))
        self.assertIn(dialog, self.owner.findChildren(FramelessDialog))


if __name__ == "__main__":
    unittest.main()
