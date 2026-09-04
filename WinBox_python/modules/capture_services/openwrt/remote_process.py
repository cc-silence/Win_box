"""OpenWrt 长时间运行进程的所有权模型。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class RemoteProcessHandle:
    """本次会话创建的远端进程句柄；停止时必须按 pid 和令牌校验所有权。"""

    pid: int
    start_token: str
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

    def start(self, program, command, session_id, remote_work_dir, cancel_event=None):
        """后台启动远端程序并登记 PID 与 Linux 进程启动标记。

        command 必须已由业务模块安全构建。启动标记取自 `/proc/<pid>/stat`，用于避免
        任务结束后 PID 被系统复用时误停止其他进程；不使用 pidof/killall。
        """

        result = self.command_runner.run(
            f"start_{program}",
            f"{command} >/dev/null 2>&1 & "
            "pid=$!; n=0; "
            "while [ ! -r \"/proc/$pid/stat\" ] && [ $n -lt 20 ]; do "
            "sleep 0.05; n=$((n+1)); done; "
            "token=$(sed 's/^.*) //' \"/proc/$pid/stat\" 2>/dev/null | cut -d ' ' -f 20); "
            "[ -n \"$token\" ] || exit 1; printf '%s %s' \"$pid\" \"$token\"",
            timeout=10,
            cancel_event=cancel_event,
        )
        identity = result.stdout.strip().split()
        if (
            result.exit_code != 0
            or len(identity) != 2
            or not identity[0].isdigit()
            or not identity[1].isdigit()
        ):
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(f"启动远端 {program} 失败：{detail or result.exit_code}")
        handle = RemoteProcessHandle(
            int(identity[0]),
            identity[1],
            str(program),
            str(session_id),
            str(remote_work_dir),
        )
        self.register(handle)
        return handle

    def is_running(self, handle, cancel_event=None):
        """同时比对 PID 和启动标记，确认仍是本任务登记的进程。"""

        current = self._handles.get(handle.session_id)
        if current != handle:
            return False
        result = self.command_runner.run(
            f"poll_{handle.program}",
            self._identity_test(handle),
            timeout=5,
            cancel_event=cancel_event,
        )
        return result.exit_code == 0

    def stop(self, handle, cancel_event=None):
        """校验身份后先 TERM 再 KILL；仅在命令成功执行后移除登记。

        远程连接中断或命令失败时保留句柄，后续恢复流程仍可按 PID 和启动标记重试；身份
        已不匹配时远端脚本安全返回成功，只移除已经失效的本地记录。
        """

        current = self._handles.get(handle.session_id)
        if current != handle:
            return True
        result = self.command_runner.run(
            f"stop_{handle.program}",
            f"{self._identity_test(handle)} || exit 0; "
            f"kill {int(handle.pid)} >/dev/null 2>&1 || true; "
            f"n=0; while {self._identity_test(handle)} && [ $n -lt 20 ]; do "
            "sleep 0.1; n=$((n+1)); done; "
            f"{self._identity_test(handle)} && "
            f"kill -9 {int(handle.pid)} >/dev/null 2>&1 || true",
            timeout=8,
            cancel_event=cancel_event,
        )
        if result.exit_code != 0:
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(
                f"停止远端 {handle.program} 失败：{detail or result.exit_code}。"
                "已保留进程恢复记录，请保持设备在线后重试清理。"
            )
        self.forget(handle.session_id)
        return True

    @staticmethod
    def _identity_test(handle):
        """生成 PID 与启动标记的只读比对片段，参数均来自已校验的数字字段。"""

        pid = int(handle.pid)
        token = str(handle.start_token)
        if not token.isdigit():
            raise ValueError("远端进程启动标记不合法。")
        return (
            f"[ \"$(sed 's/^.*) //' /proc/{pid}/stat 2>/dev/null | "
            f"cut -d ' ' -f 20)\" = \"{token}\" ]"
        )
