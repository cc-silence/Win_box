"""有后台任务时的关闭确认，复用运行时的活动快照。"""
from modules.common_widgets.common_dialogs import ConfirmDialog


def confirm_task_close(window, action):
    """返回本次关闭动作；关闭提示框则取消，不保存配置、不停止任务。"""
    if action != "exit":
        return action
    if getattr(window, "_close_task_prompt_open", False):
        return None
    runtime = window.runtime
    if getattr(runtime, "_exiting", False):
        return action
    tasks = list(dict.fromkeys(runtime.idle_blockers()))
    if not tasks:
        return action

    window._close_task_prompt_open = True
    dialog = None
    choice = None
    try:
        message = ("以下任务仍在进行：\n\n"
                   + "\n".join("• " + task for task in tasks)
                   + "\n\n最小化到托盘：任务继续在后台运行。"
                   + "\n关闭软件：退出 WinBox，当前任务会被中断；更新安装可能未完成。"
                   + "\n\n本次选择不修改设置中的关闭按钮行为。")
        dialog = ConfirmDialog(
            "仍有任务正在进行", message, window,
            yes_text="最小化到托盘", no_text="关闭软件")
        dialog.yes_button.clicked.disconnect()
        dialog.no_button.clicked.disconnect()

        def choose(action):
            nonlocal choice
            choice = action
            dialog.accept()

        dialog.yes_button.clicked.connect(lambda: choose("tray"))
        dialog.no_button.clicked.connect(lambda: choose("exit"))
        dialog.yes_button.setDefault(True)
        dialog.exec()
        return choice
    finally:
        if dialog is not None:
            dialog.deleteLater()
        window._close_task_prompt_open = False
