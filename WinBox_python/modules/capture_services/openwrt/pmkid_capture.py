"""OpenWrt 全局和过滤 PMKID 任务接口。"""


class OpenWrtPmkidCapture:
    """PMKID 任务边界；后续保留原始 PCAPNG并输出现代 22000。"""

    def __init__(self, command_runner, process_manager):
        self.command_runner = command_runner
        self.process_manager = process_manager
