"""OpenWrt 长时间运行进程的所有权模型。"""

import re
import time
from dataclasses import dataclass

from modules.capture_services.openwrt.command_builder import quote_argument
from modules.capture_services.openwrt.command_runner import require_command_completion


# 值守通道正常时，每隔这么久用一次新通道复核 PID 身份；平时存活判断零新增流量。
_SUPERVISOR_RECHECK_SECONDS = 15.0


@dataclass(frozen=True)
class RemoteProcessHandle:
    """本次会话创建的远端进程句柄；停止时必须按 pid 和令牌校验所有权。"""

    pid: int
    start_token: str
    program: str
    session_id: str
    remote_work_dir: str
    log_path: str = ""


class RemoteProcessManager:
    """记录本任务远端 PID，禁止使用 killall 影响其他会话。"""

    def __init__(self, command_runner):
        self.command_runner = command_runner
        self._handles = {}
        # session_id -> [值守通道, 通道流, 上次复核时间]；通道只做本地存活判断，
        # 不传输业务数据，不影响停止时的 PID 身份校验。
        self._supervisors = {}

    def register(self, handle):
        """登记本会话已确认启动的进程句柄。"""

        self._handles[handle.session_id] = handle

    def forget(self, session_id):
        """任务确认退出后移除句柄，不执行远端命令；值守通道只做本地回收。"""

        self._handles.pop(str(session_id), None)
        self._close_supervisor(session_id)

    def _close_supervisor(self, session_id):
        """关闭值守通道并丢弃记录；只做本地回收，不执行远端命令，可重复调用。"""

        record = self._supervisors.pop(str(session_id), None)
        if not record:
            return
        _channel, streams = record[0], record[1]
        for stream in streams[:3]:
            try:
                stream.close()
            except Exception:
                pass
        try:
            _channel.close()
        except Exception:
            pass

    def handles(self):
        """返回当前登记句柄快照，防止调用方直接修改内部字典。"""

        return tuple(self._handles.values())

    def start(self, program, command, session_id, remote_work_dir, cancel_event=None,
              max_runtime=0):
        """后台启动远端程序并登记 PID 与 Linux 进程启动标记。

        command 必须已由业务模块安全构建。标准输入重定向自 /dev/null，避免远端工具
        在 SSH 管道 stdin 上做终端相关调用；程序输出重定向到任务目录下的 `<program>.log`，
        供过早退出时回传诊断；启动标记取自 `/proc/<pid>/stat`，用于避免任务结束后 PID
        被系统复用时误停止其他进程；不使用 pidof/killall。max_runtime 为正时追加一只
        看门狗：超时后仅当 PID 身份仍对得上才 KILL，确保 SSH 中死、没人来停时进程也
        不会无限跑下去撑爆 /tmp；正常结束时看门狗因身份对不上空转退出，无残留。
        """

        log_path = f"{str(remote_work_dir).rstrip('/')}/{program}.log"
        watchdog_limit = 0
        try:
            wanted = int(max_runtime or 0)
        except (TypeError, ValueError):
            wanted = 0
        if wanted > 0:
            watchdog_limit = max(60, min(wanted, 86400))
        watchdog = ""
        if watchdog_limit > 0:
            watchdog = (
                f"; ( sleep {watchdog_limit} </dev/null >/dev/null 2>&1; "
                "if [ \"$(sed 's/^.*) //' /proc/$pid/stat 2>/dev/null | "
                "cut -d ' ' -f 20)\" = \"$token\" ]; "
                "then kill -9 $pid >/dev/null 2>&1; fi ) >/dev/null 2>&1 </dev/null &"
            )
        result = self.command_runner.run(
            f"start_{program}",
            f"{command} </dev/null >{quote_argument(log_path)} 2>&1 & "
            "pid=$!; n=0; "
            "while [ ! -r \"/proc/$pid/stat\" ] && [ $n -lt 1 ]; do "
            "sleep 1 || exit 1; n=$((n+1)); done; "
            "token=$(sed 's/^.*) //' \"/proc/$pid/stat\" 2>/dev/null | cut -d ' ' -f 20); "
            "[ -n \"$token\" ] || exit 1; "
            f"printf '%s %s' \"$pid\" \"$token\"{watchdog}",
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
            log_path,
        )
        self.register(handle)
        # 值守是纯优化：建不上就退回逐轮新通道复核，不影响正确性，不抛异常。
        try:
            self.supervise(handle, cancel_event)
        except Exception:
            pass
        return handle

    def supervise(self, handle, cancel_event=None):
        """为已登记进程建立长连接值守，成功后存活判断平时零新增通道。

        远端循环确认 PID 身份，进程结束则循环退出、通道关闭；调用方用本地
        通道状态判断，通道结束或可疑时再用一次新通道复核定夺。任何失败返回
        False，调用方退回逐轮新通道复核。
        """

        current = self._handles.get(handle.session_id)
        if current != handle:
            return False
        self._close_supervisor(handle.session_id)
        try:
            streams = self.command_runner.ssh_client.exec_command(
                f"{self._identity_test(handle)} || exit 0; "
                f"while {self._identity_test(handle)}; do sleep 2; done",
                timeout=10,
                cancel_event=cancel_event,
            )
        except Exception:
            return False
        channel = streams[3]
        try:
            watching = channel.exit_status_ready() is False
        except Exception:
            watching = False
        if not watching:
            self._close_streams(streams)
            return False
        self._supervisors[handle.session_id] = [channel, streams, time.monotonic()]
        return True

    @staticmethod
    def _close_streams(streams):
        """关闭值守打开的流与通道；只做本地回收，不执行远端命令。"""

        for stream in streams[:3]:
            try:
                stream.close()
            except Exception:
                pass
        try:
            streams[3].close()
        except Exception:
            pass

    def is_running(self, handle, cancel_event=None):
        """同时比对 PID 和启动标记，确认仍是本任务登记的进程。

        值守通道存活时直接返回 True（零新增流量）；通道结束、可疑或到复核
        周期时，用一次新通道按身份复核定夺。
        """

        current = self._handles.get(handle.session_id)
        if current != handle:
            return False
        supervised = self._supervisors.get(handle.session_id)
        if supervised is not None:
            try:
                exited = bool(supervised[0].exit_status_ready())
            except Exception:
                exited = True
            if not exited:
                if time.monotonic() - supervised[2] >= _SUPERVISOR_RECHECK_SECONDS:
                    supervised[2] = time.monotonic()
                    return self._identity_running(handle, cancel_event)
                return True
        return self._identity_running(handle, cancel_event)

    def _identity_running(self, handle, cancel_event=None):
        """一次新通道身份复核；建立后确认阶段的偶发超时给一次重试。

        通道打开超时的连接已淘汰，重试无意义直接抛；执行超时与普通失败同样
        直接抛，只有“通道已建、远端一时无响应”值得再给一次机会，诊断由执行
        层记录。
        """

        from modules.capture_services.openwrt.ssh_client import SshChannelTimeout

        try:
            result = self.command_runner.run(
                f"poll_{handle.program}",
                self._identity_test(handle),
                timeout=5,
                cancel_event=cancel_event,
            )
        except SshChannelTimeout as exc:
            if getattr(exc, "ssh_stage", "") != "exec_request":
                raise
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("OpenWrt 命令已取消。")
            time.sleep(1)
            result = self.command_runner.run(
                f"poll_{handle.program}",
                self._identity_test(handle),
                timeout=5,
                cancel_event=cancel_event,
            )
        require_command_completion(result)
        return result.exit_code == 0

    def reap_stale_processes(self, cancel_event=None, force_sids=()):
        """停止以往残留的本任务抓包进程，返回发送停止的数量；连接流程失败不抛异常。

        只认同时满足三条的进程：命令行含本任务远端会话目录（/tmp/winbox-capture
        /<sid>/）、程序名在抓包白名单（airodump-ng/hcxdumptool/reaver/aireplay-ng）、
        所属会话目录超过 10 分钟没动（给同机其他实例的活会话留余量，与残留目录和
        接口同一口径）。force_sids 是本机已知已结束任务的会话 ID，其目录不等
        10 分钟直接收（刚死就重试的连跑场景）；其他来源的一律要字母数字。先 TERM，
        2 秒内复核仍在的再 KILL；绝不使用 killall 或 pkill。PID 只取纯数字，
        不碰 init 与自身。
        """

        forced = " ".join(
            str(sid) for sid in (force_sids or ())
            if re.fullmatch(r"[A-Za-z0-9]+", str(sid) or ""))
        script = (
            "reaped=0; "
            "targets=\"\"; "
            "for d in /tmp/winbox-capture/*/; do "
            "[ -d \"$d\" ] || continue; "
            "[ -n \"$(find \"$d\" -maxdepth 0 -mmin +10 2>/dev/null)\" ] || continue; "
            "targets=\"$targets $d\"; "
            "done; "
            f"for sid in {forced or '__none__'}; do "
            "case \"$sid\" in ''|*[!A-Za-z0-9]* ) continue;; esac; "
            "d=\"/tmp/winbox-capture/$sid/\"; "
            "[ -d \"$d\" ] || continue; "
            "case \"$targets\" in *\"$d\"*) continue;; esac; "
            "targets=\"$targets $d\"; "
            "done; "
            "for d in $targets; do "
            "for c in /proc/[0-9]*/cmdline; do "
            "line=$(tr '\\0' ' ' <\"$c\" 2>/dev/null) || continue; "
            "case \"$line\" in *\"$d\"*) ;; *) continue;; esac; "
            "case \"$line\" in *airodump-ng*|*hcxdumptool*|*reaver*|*aireplay-ng*) ;; *) continue;; esac; "
            "pid=${c#/proc/}; pid=${pid%/cmdline}; "
            "case \"$pid\" in ''|*[!0-9]*|1) continue;; esac; "
            "[ \"$pid\" = \"$$\" ] && continue; "
            "kill \"$pid\" 2>/dev/null || continue; "
            "reaped=$((reaped+1)); "
            "n=0; while [ -d \"/proc/$pid\" ] && [ $n -lt 2 ]; do sleep 1; n=$((n+1)); done; "
            "[ -d \"/proc/$pid\" ] && kill -9 \"$pid\" 2>/dev/null; "
            "done; "
            "done; "
            "echo \"reaped=$reaped\""
        )
        try:
            result = self.command_runner.run(
                "reap_stale_processes", script, timeout=60, cancel_event=cancel_event
            )
        except Exception:
            return 0
        if result.cancelled or result.timed_out or result.exit_code != 0:
            return 0
        match = re.search(r"reaped=(\d+)", result.stdout or "")
        return int(match.group(1)) if match else 0

    def stop(self, handle, cancel_event=None):
        """校验身份后先 TERM 再 KILL；仅在命令成功执行后移除登记。

        远程连接中断或命令失败时保留句柄，后续恢复流程仍可按 PID 和启动标记重试；身份
        已不匹配时远端脚本安全返回成功，只移除已经失效的本地记录。
        """

        current = self._handles.get(handle.session_id)
        if current != handle:
            return True
        # 先关值守：远端等待循环随进程结束自行退出，客户端先关则更快释放通道；
        # 停止失败时句柄保留，存活判断自动退回新通道复核。
        self._close_supervisor(handle.session_id)
        result = self.command_runner.run(
            f"stop_{handle.program}",
            f"{self._identity_test(handle)} || exit 0; "
            f"kill {int(handle.pid)} >/dev/null 2>&1 || true; "
            f"n=0; while {self._identity_test(handle)} && [ $n -lt 2 ]; do "
            "sleep 1 || exit 1; n=$((n+1)); done; "
            f"{self._identity_test(handle)} && "
            f"kill -9 {int(handle.pid)} >/dev/null 2>&1; "
            f"n=0; while {self._identity_test(handle)} && [ $n -lt 2 ]; do "
            "sleep 1 || exit 1; n=$((n+1)); done; "
            f"! {self._identity_test(handle)}",
            timeout=8,
            cancel_event=cancel_event,
        )
        if result.exit_code != 0 or result.timed_out or result.cancelled:
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(
                f"停止远端 {handle.program} 失败：{detail or result.exit_code}。"
                "已保留进程恢复记录，请保持设备在线后重试清理。"
            )
        self.forget(handle.session_id)
        return True

    def read_log_tail(self, handle, lines=20, cancel_event=None):
        """读取远端程序日志末尾用于诊断；任何失败返回空字符串，不抛异常。"""

        try:
            count = max(1, min(int(lines), 100))
        except (TypeError, ValueError):
            count = 20
        if not handle.log_path:
            return ""
        try:
            result = self.command_runner.run(
                f"read_{handle.program}_log",
                f"tail -n {count} {quote_argument(handle.log_path)} 2>/dev/null",
                timeout=8,
                cancel_event=cancel_event,
            )
        except Exception:
            return ""
        if result.exit_code != 0:
            return ""
        return (result.stdout or "").strip()

    def early_exit_detail(self, handle, cancel_event=None, limit=500):
        """返回截断后的远端日志末尾，供过早退出的错误信息使用；无日志返回空字符串。"""

        tail = self.read_log_tail(handle, 20, cancel_event).strip()
        if not tail:
            return ""
        try:
            limit = max(50, min(int(limit), 2000))
        except (TypeError, ValueError):
            limit = 500
        if len(tail) > limit:
            tail = "..." + tail[-limit:]
        return tail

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
