from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (QMessageBox, QCheckBox)
from shutdown import Shutdown


class Message(object):
    space = " "

    @classmethod
    def info(cls, msg, parent=None):
        QMessageBox.information(parent, "提示", cls.format(msg))

    @classmethod
    def warning(cls, msg, parent=None):
        QMessageBox.warning(parent, "警告", cls.format(msg))

    @classmethod
    def error(cls, msg, parent=None):
        QMessageBox.critical(parent, "错误", cls.format(msg))

    @classmethod
    def format(cls, msg):
        return f"\n{msg}{cls.space * 5}\n"

    @classmethod
    def reboot(cls, msg, parent=None, cb_text="", callback=None, flag=1):
        # flag 1 是重启， 2 是 关机， 4 是 关闭， 传入相关数或者组合，确定 callback 在什么情况下被调用

        dia = QMessageBox(parent)
        dia.setWindowTitle("提示")
        dia.setText(cls.format(msg))
        dia.setIcon(QMessageBox.Information)

        cb = QCheckBox(cb_text)
        if cb_text:
            dia.setCheckBox(cb)

        btn_reboot = dia.addButton("重启", QMessageBox.ActionRole)
        btn_shutdown = dia.addButton("关机", QMessageBox.ActionRole)
        btn_close = dia.addButton("关闭", QMessageBox.ActionRole)

        dia.exec()

        if dia.clickedButton() == btn_reboot:
            if cb_text and cb.isChecked() and 1 & flag:
                callback(exit_flag=1)

            Shutdown.reboot()

        elif dia.clickedButton() == btn_shutdown:
            if cb_text and cb.isChecked() and 2 & flag:
                callback(exit_flag=2)

            Shutdown.shutdown()

        elif dia.clickedButton() == btn_close:
            if cb_text and cb.isChecked() and 4 & flag:
                callback(exit_flag=4)


class _QMessage(QObject, Message):
    error_signal = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.error_signal.connect(self.error)

    def error(self,msg):
        self.error_signal.emit(msg)


QMessage = _QMessage()