"""OpenWrt 在线密码字典验证任务接口。"""


class OpenWrtPasswordVerifier:
    """隔离高副作用密码验证，不与普通抓包或 WPS 实现混合。"""

    def __init__(self, command_runner):
        self.command_runner = command_runner
