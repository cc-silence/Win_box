import sys
import threading
import typing

from PySide6.QtCore import QThread, Signal, QObject
from PySide6.QtWidgets import QApplication, QMessageBox


class _ATCApiObject(QObject):
    def _callback(self, callback, args, kwargs):
        callback(*args, *kwargs)


class ATCApi(QObject):
    """
    ATCApi -> ApplicationThreadCallApi
    此类用于在线程中调用主线程执行某些任务，例如创建界面，弹出提示等
    请注意：如果主线程处于阻塞状态，则回调函数会在主线程空闲后执行。
    使用方法：
    ---------------------
    class Thread(QThread):
        def run(self):
            atc_api = ATCApi()
            atc_api.call(self.main_task)

        def main_task(self):/home/wo/桌面/Dev
            # do task...
            pass
    ---------------------
    class Thread(QThread):
        def run(self):
            atc_api = ATCApi()
            result = atc_api.call_wait(self.main_task)


        def main_task(self):
            # do task...
            pass
            return result
    ---------------------
    # 你可以在任何需要的地方创建他，或者在全局创建一份，但请确保他在Application之后被创建
    atc_api = ATCApi()  # global variable
    """
    __instance = None
    __initialize = False

    callback_signal = Signal(object, object, object)

    def __new__(cls, *args, **kwargs):
        if cls.__instance is None:
            cls.__instance = super().__new__(cls)
        return cls.__instance

    def __init__(self):
        if type(self).__initialize:
            return
        super(ATCApi, self).__init__()
        self._app = None
        self._object = _ATCApiObject()

        self.initialize()
        type(self).__initialize = True

    def initialize(self):
        """
        初始化ACTApi
        :return:
        """
        if self._app:
            return
        self._app = QApplication.instance()
        if self._app is None:
            return
        self._object.moveToThread(self._app.thread())
        try:
            self.disconnect(self)
        except Exception:
            pass
        self.callback_signal.connect(self._object._callback)

    def is_main_thread(self):
        return self._app.thread() == QThread.currentThread() if self._app else True

    def call(self, callback, *args, **kwargs):
        """
        将执行函数发送到主线程的事件队列后立即返回
        :param callback: 回调函数
        :param args: 位置参数
        :param kwargs: 关键字参数
        :return:
        """
        self.initialize()
        if self._app is None:
            callback(*args, **kwargs)
        else:
            self.callback_signal.emit(callback, args, kwargs)

    def call_wait(self, callback, *args, **kwargs) -> typing.Any:
        """
        将回调函数发送到主线程事件队列或等待回调函数执行完毕，并返回其执行结果
        :param callback: 回调函数
        :param args: 位置参数
        :param kwargs: 关键字参数
        :return: result
        """
        self.initialize()
        result = None
        if self.is_main_thread() or self._app is None:  # 如果当前就是主线程则直接执行
            result = callback(*args, **kwargs)
        else:
            event = threading.Event()

            def callback_wait(*args, **kwargs):
                nonlocal result
                try:
                    result = callback(*args, **kwargs)
                finally:
                    event.set()

            self.callback_signal.emit(callback_wait, args, kwargs)
            event.wait()
        return result

    def _callback(self, callback, args, kwargs):
        callback(*args, **kwargs)

    def setParent(self, parent: QObject) -> None:
        """
        不允许设置父对象
        :param parent:
        :return:
        """
        pass


AtcApi = ATCApi()


def my_message_box(title, text):
    print(QMessageBox.information(None, title, text))

    return 100


def thread_main():
    atc_api = ATCApi()
    print(atc_api.call(my_message_box, 'call', 'Hello World!'))
    print(atc_api.call_wait(my_message_box, 'call_wait', 'Hello World!'))


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    t = threading.Thread(target=thread_main)
    t.start()

    sys.exit(app.exec())


if __name__ == '__main__':
    main()
