import time

from PySide6.QtCore import QMutex
from PySide6.QtWidgets import QApplication

_G_Mutex = QMutex()


class AppRefresh:
    def refresh(self):
        """
        界面刷新
        """
        # 执行应用程序的消息循环
        # 确保QApplication.processEvents()方法不会并行运行多个
        # 防止短时间内过多的执行确保QApplication.processEvents导致的Python栈空间不足（最大递归深度）
        if _G_Mutex.try_lock():
            QApplication.processEvents()
            _G_Mutex.unlock()