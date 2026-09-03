"""OpenWrt 长时间运行进程的所有权模型。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class RemoteProcessHandle:
    """本次会话创建的远端进程句柄；停止时必须按 pid 和令牌校验所有权。"""

    pid: int
    program: str
    session_id: str
    remote_work_dir: str


class RemoteProcessManager:
    """记录本任务远端 PID，禁止使用 killall 影响其他会话。"""

    def __init__(self, command_runner):
        self.command_runner = command_runner
        self._handles = {}

    def register(self, handle):
        """登记本会话已确认启动的进程句柄。"""

        self._handles[handle.session_id] = handle

    def forget(self, session_id):
        """任务确认退出后移除句柄，不执行远端命令。"""

        self._handles.pop(str(session_id), None)

    def handles(self):
        """返回当前登记句柄快照，防止调用方直接修改内部字典。"""

        return tuple(self._handles.values())
