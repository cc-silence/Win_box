"""OpenWrt Reaver/WPS 任务接口。"""


class OpenWrtWpsCapture:
    """普通 Pin、快速 Pin、Pixie Dust 和会话恢复的统一后端边界。"""

    def __init__(self, command_runner, process_manager):
        self.command_runner = command_runner
        self.process_manager = process_manager
