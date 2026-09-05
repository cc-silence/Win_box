"""OpenWrt 全局和过滤 PMKID 任务接口。"""

import time
from dataclasses import dataclass
from pathlib import PurePosixPath

from modules.capture_services.openwrt.command_builder import normalize_bssid, quote_argument
from modules.capture_services.openwrt.wireless_diagnostics import (
    collect_tool_failure_diagnostics,
)


@dataclass(frozen=True)
class PmkidCaptureResult:
    """PMKID 任务保留的原始 PCAPNG 产物；不在此阶段声称已转换或破解。"""

    pcapng_path: str
    filtered_bssids: tuple = ()


@dataclass(frozen=True)
class PmkidCaptureUpdate:
    """PMKID worker 发送给主线程的有限时长进度。"""

    elapsed: int
    total: int


class OpenWrtPmkidCapture:
    """执行受控 PMKID 原始包采集，不执行转换、破解、主动 beacon 或断连。"""

    def __init__(self, command_runner, process_manager):
        self.command_runner = command_runner
        self.process_manager = process_manager

    def capture(
        self,
        workspace,
        monitor_interface,
        session_id,
        seconds,
        selected_bssids,
        workspace_manager,
        cancel_event=None,
        progress_callback=None,
    ):
        """采集限定时间的原始 PCAPNG，并按需要上传 BSSID 过滤列表。

        `hcxdumptool` 不追加 `--active_beacon`，不会主动发送 beacon 或 deauth。过滤
        模式只接收用户已在共享表中选择的 BSSID。返回原始包路径，转换为 22000 留给
        独立转换器处理，转换失败也绝不删除该原始包。
        """

        duration = max(5, min(int(seconds), 3600))
        self._verify_monitor(monitor_interface, cancel_event)
        remote_pcapng = PurePosixPath(workspace.remote_dir) / "pmkid.pcapng"
        command = (
            "hcxdumptool "
            f"-i {quote_argument(monitor_interface)} -o {quote_argument(str(remote_pcapng))} "
            "--enable_status=15"
        )
        filtered_bssids = tuple(normalize_bssid(value) for value in selected_bssids)
        if filtered_bssids:
            local_filter = workspace.local_dir / "pmkid_filter_ap.txt"
            # hcxdumptool 过滤文件使用无冒号 MAC，每行一个；来自已校验 BSSID。
            local_filter.write_text(
                "\n".join(value.replace(":", "") for value in filtered_bssids) + "\n",
                encoding="ascii",
            )
            remote_filter = PurePosixPath(workspace.remote_dir) / "pmkid_filter_ap.txt"
            workspace_manager.upload_atomic(local_filter, remote_filter)
            command += (
                " --filtermode=2"
                f" --filterlist_ap={quote_argument(str(remote_filter))}"
            )
        handle = self.process_manager.start(
            "hcxdumptool",
            command,
            session_id,
            str(workspace.remote_dir),
            cancel_event,
        )
        body_failed = True
        try:
            started = time.monotonic()
            deadline = started + duration
            last_second = -1
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("PMKID 抓包已取消。")
                if not self.process_manager.is_running(handle, cancel_event):
                    detail = self.process_manager.early_exit_detail(handle, cancel_event)
                    diag_name = collect_tool_failure_diagnostics(
                        self.command_runner,
                        workspace,
                        workspace_manager,
                        "hcxdumptool",
                        cancel_event,
                    )
                    raise RuntimeError(
                        "hcxdumptool 在抓包完成前意外退出，请检查路由器无线驱动和工具版本。"
                        + (f"远端日志末尾：{detail}" if detail else "")
                        + ("；无线诊断已一并保留。" if diag_name else "")
                    )
                elapsed = min(duration, int(time.monotonic() - started))
                if progress_callback is not None and elapsed != last_second:
                    progress_callback(PmkidCaptureUpdate(elapsed, duration))
                    last_second = elapsed
                time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
            body_failed = False
        finally:
            try:
                self.process_manager.stop(handle)
            except Exception:
                # 停止命令失败时句柄已由管理器保留；任务主体已失败时优先报告原错误。
                if not body_failed:
                    raise
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("PMKID 抓包已取消。")
        exists = self.command_runner.run(
            "verify_pmkid_pcapng",
            f"test -s {quote_argument(str(remote_pcapng))}",
            timeout=8,
            cancel_event=cancel_event,
        )
        if exists.exit_code != 0:
            raise RuntimeError("PMKID 抓包没有生成原始 PCAPNG，请确认目标频段和无线驱动支持。")
        local_pcapng = workspace.local_dir / "pmkid.pcapng"
        workspace_manager.download_atomic(remote_pcapng, local_pcapng)
        if progress_callback is not None:
            progress_callback(PmkidCaptureUpdate(duration, duration))
        return PmkidCaptureResult(str(local_pcapng), filtered_bssids)

    def _verify_monitor(self, monitor_interface, cancel_event):
        """确认 monitor 接口存在且处于 monitor 类型，否则直接抛错。

        hcxdumptool 初始化失败时只报射频错误，不指明接口问题；这里先行排除，
        让用户看到确切原因。副作用：执行只读的 `iw dev info`。
        """

        result = self.command_runner.run(
            "verify_monitor_state",
            f"iw dev {quote_argument(monitor_interface)} info 2>/dev/null",
            timeout=10,
            cancel_event=cancel_event,
        )
        if result.exit_code != 0 or "type monitor" not in (result.stdout or ""):
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(
                f"monitor 接口状态异常，无法启动 PMKID 抓包：{detail or result.exit_code}。"
            )
