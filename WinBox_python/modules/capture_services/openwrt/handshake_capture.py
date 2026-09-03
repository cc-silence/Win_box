"""OpenWrt 定向四次握手任务接口。"""


class OpenWrtHandshakeCapture:
    """按目标抓取握手；主动断连必须由页面提前确认后作为普通参数传入。"""

    def __init__(self, command_runner, process_manager):
        self.command_runner = command_runner
        self.process_manager = process_manager
