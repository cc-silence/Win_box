"""OpenWrt Wi-Fi 扫描任务接口。"""


class OpenWrtWifiScanner:
    """负责远端 airodump 扫描和 AP 模型更新，不负责页面表格。"""

    def __init__(self, command_runner, process_manager):
        self.command_runner = command_runner
        self.process_manager = process_manager
