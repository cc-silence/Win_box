__all__ = [
    'Console'
]

import re

from PySide6.QtWidgets import (QFrame, QTextEdit, QLabel, QGridLayout)
from PySide6.QtGui import (QTextCursor, )
from utils import Utils
from QtUI.network_packet_capture import Console_ui


class Console(QFrame, Console_ui.Ui_test):
    """
    显示输出信息，作为控制台用
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        super().setupUi(self)
        # self.layout = QGridLayout(self)
        # self.label = QLabel("显示信息：")
        # self.setObjectName("test")
        # self.text = QTextEdit(self)
        # self.text.setReadOnly(True)
        # self.text.setAcceptDrops(False)
        #
        # self.layout.addWidget(self.label)
        # self.layout.addWidget(self.text)
        self.__process_pattern = re.compile("\d+%|\..+\d+?")

    def clear(self):
        """
        清除控制台显示信息
        """
        self.text.clear()
        self.recover_color()

    def append(self, info: str):
        # self.text.setFocus()
        #
        # self.text.moveCursor(QTextCursor.End, QTextCursor.MoveAnchor)
        # self.text.moveCursor(QTextCursor.StartOfLine, QTextCursor.MoveAnchor)
        # self.text.moveCursor(QTextCursor.End, QTextCursor.KeepAnchor)
        # last_line = self.text.textCursor().selectedText().strip()
        # last_res = re.search(self.__process_pattern, last_line)
        # current_res = re.search(self.__process_pattern, info)
        # if last_res and current_res:
        #     self.text.textCursor().removeSelectedText()
        #     self.text.textCursor().deletePreviousChar()
        #
        # cursor = self.text.textCursor()
        # cursor.setPosition(QTextCursor.End)
        # self.text.setTextCursor(cursor)
        # self.text.moveCursor(QTextCursor.End)

        # cursor = self.text.textCursor()
        # # cursor.movePosition(QTextCursor.End)
        # cursor.select(QTextCursor.LineUnderCursor)
        # last_line = cursor.selectedText().strip()
        # cursor.clearSelection()
        # last_res = re.search(self.__process_pattern, last_line)
        # current_res = re.search(self.__process_pattern, info)
        # if last_res and current_res:
        #     print(last_res.group(), current_res)
        #     cursor.removeSelectedText()
        #     cursor.deletePreviousChar()
        #
        # self.text.setTextCursor(cursor)
        # self.text.moveCursor(QTextCursor.End)
        if info.find("</font>") == -1:
            info = f"<font style='color: rgb(210, 210, 210);'>{info}</font>"
        self.text.append(info)
        self.text.ensureCursorVisible()

    def info(self,msg):
        if msg.find("</font>") == -1:
            msg = f"<font style='color: #ffffff;'>{msg}</font>"
        self.append(msg)

    def warning(self,msg):
        if msg.find("</font>") == -1:
            msg = f"<font style='color: #ffb900;'>{msg}</font>"
        self.append(msg)

    def error(self, msg):
        if msg.find("</font>") == -1:
            msg = f"<font style='color: #c92a2a;'>{msg}</font>"
        self.append(msg)

    def recover_color(self):
        self.setStyleSheet(Utils.foreground_color + ";")

    def move_to_end(self):
        """
        移动光标到末尾
        """
        self.text.setFocus()
        # cursor = self.text.textCursor()

        # cursor.movePosition(QTextCursor.EndOfWord)
        # self.text.setTextCursor(cursor)
        self.text.moveCursor(QTextCursor.End)
        self.text.ensureCursorVisible()

    def get_text(self, is_html=False):

        if is_html:
            return self.text.toHtml()

        return self.text.toPlainText()