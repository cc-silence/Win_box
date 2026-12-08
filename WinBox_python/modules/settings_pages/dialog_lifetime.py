"""设置页面临时弹窗的明确所有权，不改变可重复使用弹窗的默认行为。"""

from contextlib import contextmanager


@contextmanager
def temporary_dialog(dialog):
    """在结果读取完毕后释放一次性弹窗，确认、取消和异常都执行收尾。

    参数：dialog 是由调用方新建的弹窗；结果和业务字段必须在 with 块内读取。
    副作用：离开作用域时隐藏弹窗，并交由 Qt 安全销毁其控件树。
    限制：不用于缓存后重新打开的弹窗，也不用于由后台服务继续持有的任务窗口。
    """
    try:
        yield dialog
    finally:
        dialog.hide()
        dialog.deleteLater()
