"""OpenWrt monitor 接口事务边界。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class RadioSessionRecord:
    """只记录本会话创建或修改的无线对象，用于精确恢复。"""

    session_id: str
    radio: str
    interface: str
    uci_section: str
    original_state_path: str = ""


class OpenWrtRadioSession:
    """负责创建和恢复本任务 monitor，不删除默认 AP 或其他 monitor。"""

    def __init__(self, command_runner):
        self.command_runner = command_runner
        self.record = None

    @property
    def active(self):
        """返回是否已记录本次 monitor 会话。"""

        return self.record is not None

    def clear_record(self):
        """确认远端恢复完成后清除内存记录，不执行命令。"""

        self.record = None
