from threading import Lock
# from PySide6.QtCore import QMutex


class MutexContextManager:
    def __init__(self):
        self._mutex = Lock()  # 上下文互斥锁

    # Mutex
    def __enter__(self):
        self.acquire()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()

    def acquire(self):
        self._mutex.acquire()

    def release(self):
        self._mutex.release()


def mutex_function(func):
    def safety_function(self,*args,**kwargs):
        with self:
            return func(self, *args, **kwargs)
    return safety_function
