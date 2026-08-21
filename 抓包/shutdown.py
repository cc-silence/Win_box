import os
import platform

from PySide6.QtWidgets import (QMenu, QGraphicsDropShadowEffect)
from PySide6.QtGui import (QAction, QIcon, QColor)
from PySide6.QtCore import (Qt, )


class Shutdown(QMenu):
    """"
    关机菜单
    """

    def __init__(self, parent):
        super().__init__(parent)

        self.setAttribute(Qt.WA_TranslucentBackground)
        self.shadow = QGraphicsDropShadowEffect(self)
        self.shadow.setOffset(0, 1)
        self.shadow.setColor(QColor(0, 0, 0, 150))
        self.shadow.setBlurRadius(12)
        self.setGraphicsEffect(self.shadow)

        self.setTitle("关机")
        self.setIcon(QIcon(":/icons/images/icons/shutdown.png"))

        self.action_shutdown = self.addAction("关机")
        self.action_shutdown.setIcon(QIcon(":/icons/images/icons/shutdown_action.png"))
        # self.addSeparator()

        self.action_reboot = self.addAction("重启")
        self.action_reboot.setIcon(QIcon(":/icons/images/icons/reboot.png"))
        # self.addSeparator()

        # self.action_logout = self.addAction("注销")
        # self.action_logout.setIcon(QIcon(":/icons/images/icons/logout.png"))
        # self.addSeparator()

        self.action_lock_screen = self.addAction("锁屏")
        self.action_lock_screen.setIcon(QIcon(":/icons/images/icons/lock.png"))

        # 设置信号与槽
        self.slots()

    def slots(self):
        self.action_shutdown.triggered.connect(self.shutdown)
        self.action_reboot.triggered.connect(self.reboot)
        # self.action_logout.triggered.connect(self.logout)
        self.action_lock_screen.triggered.connect(self.lock_screen)

    @classmethod
    def shutdown(cls):
        """
        关机
        """
        if platform.system() == 'Windows':
            os.system("shutdown /s /t 30")
        else:
            os.system("shutdown now")

    @classmethod
    def reboot(cls):
        if platform.system() == 'Windows':
            os.system("shutdown /r /t 30")
        else:
            """
        重启
        """
        os.system("reboot")

    @classmethod
    def logout(cls):
        """
        注销
        """
        os.system("logout")

    @classmethod
    def lock_screen(cls):
        if platform.system() == 'Windows':
            os.system("rundll32.exe user32.dll,LockWorkStation")
        else:
            """
        锁屏
        """
        os.system("dm-tool lock")
