"""OpenWrt 定向四次握手任务接口。"""

import time
from dataclasses import dataclass
from pathlib import PurePosixPath

from modules.capture_services.openwrt.command_builder import (
    normalize_bssid,
    normalize_channel,
    quote_argument,
)


@dataclass(frozen=True)
class HandshakeCaptureResult:
    """H 任务保留的原始 CAP 产物；文件存在不代表已经包含有效握手。"""

    cap_path: str
    bssid: str
    ssid: str


@dataclass(frozen=True)
class HandshakeCaptureUpdate:
    """H worker 发给主线程的有限时长进度，不直接修改页面。"""

    elapsed: int
    total: int


class OpenWrtHandshakeCapture:
    """按目标抓取握手；主动断连必须由页面提前确认后作为普通参数传入。"""

    def __init__(self, command_runner, process_manager):
        self.command_runner = command_runner
        self.process_manager = process_manager

    def capture_passive(
        self,
        workspace,
        monitor_interface,
        session_id,
        target,
        seconds,
        workspace_manager,
        cancel_event=None,
        progress_callback=None,
    ):
        """被动采集单个目标的原始 CAP，不发送主动无线帧。

        参数：target 是已扫描的 AccessPointInfo；seconds 是有限总时长。返回
        HandshakeCaptureResult。副作用：启动并停止本任务 A 工具进程、同步原始 CAP；
        不执行主动断连、不修改 UCI，调用方负责 M 接口和工作目录的最终清理。
        """

        bssid = normalize_bssid(target.bssid)
        channel = normalize_channel(target.channel)
        duration = max(5, min(int(seconds), 3600))
        prefix = PurePosixPath(workspace.remote_dir) / "handshake"
        remote_cap = PurePosixPath(f"{prefix}-01.cap")
        command = (
            "airodump-ng "
            f"--bssid {quote_argument(bssid)} --channel {channel} "
            "--write-interval 1 --output-format pcap "
            f"--write {quote_argument(str(prefix))} {quote_argument(monitor_interface)}"
        )
        handle = self.process_manager.start(
            "airodump-ng",
            command,
            session_id,
            str(workspace.remote_dir),
            cancel_event,
        )
        try:
            started = time.monotonic()
            deadline = started + duration
            last_second = -1
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("定向握手抓包已取消。")
                if not self.process_manager.is_running(handle, cancel_event):
                    raise RuntimeError(
                        "定向抓包进程在完成前意外退出，请检查目标信道、无线驱动和工具版本。"
                    )
                elapsed = min(duration, int(time.monotonic() - started))
                if progress_callback is not None and elapsed != last_second:
                    progress_callback(HandshakeCaptureUpdate(elapsed, duration))
                    last_second = elapsed
                time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
        finally:
            self.process_manager.stop(handle)
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("定向握手抓包已取消。")
        exists = self.command_runner.run(
            "verify_handshake_cap",
            f"test -s {quote_argument(str(remote_cap))}",
            timeout=8,
            cancel_event=cancel_event,
        )
        if exists.exit_code != 0:
            raise RuntimeError(
                "定向抓包没有生成原始 CAP，请确认目标仍在当前信道并检查无线驱动。"
            )
        local_cap = workspace.local_dir / "handshake.cap"
        workspace_manager.download_atomic(remote_cap, local_cap)
        if progress_callback is not None:
            progress_callback(HandshakeCaptureUpdate(duration, duration))
        return HandshakeCaptureResult(
            str(local_cap),
            bssid,
            str(target.ssid or ""),
        )
