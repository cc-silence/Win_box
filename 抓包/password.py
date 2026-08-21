import os
import subprocess
import sys
import platform
from PySide6.QtWidgets import (QDialog, QLabel, QLineEdit, QSizePolicy,
                               QPushButton, QGridLayout, QHBoxLayout)
from PySide6.QtGui import (QKeyEvent, QIcon)
from PySide6.QtCore import (QSize, )
from PySide6.QtCore import Qt
from message import Message


class Password(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.icon_eye_open = QIcon(":/icons/images/icons/eye_open.png")
        self.icon_eye_close = QIcon(":/icons/images/icons/eye_close.png")
        self._password_width = 420
        self._password_height = 150

        self.setWindowTitle("请输入用户密码")
        self.setFixedSize(self._password_width, self._password_height)
        self._password = ""
        self.grid = QGridLayout(self)
        self.label = QLabel("请输入您的用户密码!!")
        size_policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.label.setSizePolicy(size_policy)

        self.grid.addWidget(self.label)
        # 添加密码输入
        hbox = QHBoxLayout()
        self.line_edit = QLineEdit()
        self.line_edit.setEchoMode(QLineEdit.Password)
        self.show_password_btn = QPushButton("  显示密码")
        self.show_password_btn.setMinimumWidth(140)
        self.show_password_btn.setIconSize(QSize(24, 24))
        self.show_password_btn.setIcon(self.icon_eye_close)
        hbox.addWidget(self.line_edit)
        hbox.addWidget(self.show_password_btn)
        self.grid.addLayout(hbox, self.grid.rowCount(), 0)

        # 确定和取消按钮
        hbox = QHBoxLayout()
        self.ok_btn = QPushButton("确定")
        self.cancel_btn = QPushButton("取消")
        hbox.addWidget(self.ok_btn)
        hbox.addWidget(self.cancel_btn)
        self.grid.addLayout(hbox, self.grid.rowCount(), 0)

        # 设置信号与槽
        self.set_slot()

    def set_slot(self):
        """
        设置信号与槽
        """
        self.cancel_btn.clicked.connect(self.cancel)
        self.ok_btn.clicked.connect(self._get_password)
        self.show_password_btn.clicked.connect(self.show_password)

    def cancel(self):
        """
        取消关闭窗口，并将密码置空
        """
        self._password = ""
        self.close()

    def show_password(self):
        """
        设置密码的显示和关闭状态
        """
        echo_mode = self.line_edit.echoMode()
        if echo_mode == QLineEdit.Password:
            self.line_edit.setEchoMode(QLineEdit.Normal)
            self.show_password_btn.setText("  隐藏密码")
            self.show_password_btn.setIcon(self.icon_eye_open)
        else:
            self.line_edit.setEchoMode(QLineEdit.Password)
            self.show_password_btn.setText("  显示密码")
            self.show_password_btn.setIcon(self.icon_eye_close)

    def _get_password(self):
        """
        根据输入的密码验证是否正确
        """
        text = self.line_edit.text()
        if not text:
            self._password = ""
            Message.warning("没有输入密码，请输入密码后重试!")
            return

        if self.verify_password(text):
            self._password = text
            self.close()
        else:
            self._password = ""
            Message.error("输入的密码错误，请重新输入！")

    def keyPressEvent(self, ev: QKeyEvent):
        """
         重写键盘事件，增加esc关闭窗口的功能,
         捕获回车事件，改为验证密码输入
        """
        key = ev.key()
        if key == Qt.Key_Escape:
            self._password = ""
            self.close()
        elif key == Qt.Key_Enter or key == Qt.Key_Return:
            self._get_password()
        else:
            super().keyPressEvent(ev)

    # utils 中有调用此函数
    @staticmethod
    def verify_password(password):
        """
        验证密码
        在Linux上使用sudo验证，在Windows上通过简单检查
        """
        if platform.system() == 'Windows':
            # Windows上不支持sudo，允许任何密码（因为Windows使用自己的权限机制）
            # 实际项目中可以根据需要实现Windows特定的权限验证
            return password.encode() if password else b''
        else:
            # Linux上使用sudo验证
            env = os.environ.copy()
            if "LD_LIBRARY_PATH" in env:
                env.pop("LD_LIBRARY_PATH")

            cmd = ["sudo", "--stdin", "whoami"]
            # 开启管道输入
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    start_new_session=True, env=env)
            # 输入密码,转为byte,去除特殊字符的问题
            stdout, stderr = proc.communicate(password.encode())
            return stdout

    @property
    def password(self):
        return self._password

    @password.setter
    def password(self, passwd):
        self._password = passwd
