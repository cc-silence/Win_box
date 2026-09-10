"""OpenWrt 全局和过滤 PMKID 任务接口。"""

import time
from dataclasses import dataclass
from pathlib import PurePosixPath

from modules.capture_services.openwrt.command_builder import normalize_bssid, quote_argument
from modules.capture_services.openwrt.device_probe import (
    monitor_lost_note,
    read_monitor_status,
)
from modules.capture_services.openwrt.result_converter import analyze_handshake_cap, convertible_pairs
from modules.capture_services.openwrt.wireless_diagnostics import (
    collect_tool_failure_diagnostics,
)


@dataclass(frozen=True)
class PmkidCaptureResult:
    """PMKID 任务保留的原始 PCAPNG 产物；不在此阶段声明已获得有效 PMKID。"""

    pcapng_path: str
    filtered_bssids: tuple = ()
    verdict: str = "unknown"
    verdict_detail: str = ""
    convertible_count: int = 0
    pmkid_count: int = 0
    hc22000_files: tuple = ()
    hc22000_note: str = ""
    finished_early: bool = False
    early_reason: str = ""


@dataclass(frozen=True)
class PmkidCaptureUpdate:
    """PMKID worker 发送给主线程的有限时长进度。"""

    elapsed: int
    total: int


class _WextInitializationError(RuntimeError):
    """工具旧式 WEXT 初始化失败，禁止按退出后的接口状态重试。"""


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
        active_beacon=False,
        idle_timeout=180,
        recover_monitor=None,
    ):
        """采集限定时间的原始 PCAPNG，并按需要上传 BSSID 过滤列表。

        active_beacon 为真时追加 `--active_beacon`，主动发射 beacon 引诱客户端
        与 AP 交互（来包快，但需注入能力且会暴露；默认关闭，开启必须经用户确认）。
        过滤模式只接收用户已在共享表中选择的 BSSID。recover_monitor 透传给启动
        自检（M 接口丢失或被关闭时重建一次并重跑自检）。返回原始包路径，转换为
        22000 留给独立转换器处理，转换失败也绝不删除该原始包。
        """

        duration = max(5, min(int(seconds), 3600))
        self._verify_monitor(monitor_interface, cancel_event)
        # 启动自检：空跑约 6 秒，hcxdumptool 初始化失败会立刻退出，
        # 把远端日志原文带回来再定是驱动、接口还是参数问题。
        self._probe_startup(
            monitor_interface, session_id, workspace, workspace_manager, cancel_event, active_beacon,
            recover_monitor,
        )
        remote_pcapng = PurePosixPath(workspace.remote_dir) / "pmkid.pcapng"
        command = (
            "hcxdumptool "
            f"-i {quote_argument(monitor_interface)} -o {quote_argument(str(remote_pcapng))} "
            + ("--active_beacon " if active_beacon else "")
            + "--enable_status=15"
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
        # 无新数据超时：文件大小长期不变说明空域没新包，提前收工；
        # 0 表示关闭该功能。计时从首次见到非零文件开始，从未有数据则跑满全程。
        idle_limit = max(0, min(int(idle_timeout or 0), 3600))
        body_failed = True
        finished_early = False
        early_reason = ""
        content_check_at = None
        try:
            started = time.monotonic()
            deadline = started + duration
            last_second = -1
            last_size = -1
            idle_since = None
            size_check_at = started + 15
            if filtered_bssids:
                content_check_at = started + 60
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("PMKID 抓包已取消。")
                now = time.monotonic()
                if idle_limit > 0 and now >= size_check_at:
                    size = self._remote_file_size(remote_pcapng, cancel_event)
                    if size is not None and size > 0:
                        if size != last_size:
                            last_size = size
                            idle_since = now
                        elif idle_since is not None and now - idle_since >= idle_limit:
                            finished_early = True
                            early_reason = "包文件长时间无新数据，提前结束。"
                            break
                    size_check_at = now + 15
                if content_check_at is not None and now >= content_check_at:
                    if self._all_filtered_done(
                        workspace, workspace_manager, remote_pcapng,
                        filtered_bssids, cancel_event,
                    ):
                        finished_early = True
                        early_reason = "选中目标已全部出可跑包结果，提前结束。"
                        break
                    content_check_at = now + 60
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
                        + monitor_lost_note(
                            self.command_runner, monitor_interface, cancel_event
                        )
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
        return PmkidCaptureResult(
            str(local_pcapng), filtered_bssids,
            finished_early=finished_early, early_reason=early_reason,
        )

    def _all_filtered_done(
        self, workspace, workspace_manager, remote_pcapng, filtered_bssids, cancel_event
    ):
        """检查选中目标是否全部已有可跑包组合，异常返回 False 等下轮。

        下载当前快照到本地临时文件再分析；远端增长中文件读到的是某一时刻快照，
        解析器可处理截断，失败不中断任务。
        """

        try:
            live = workspace.local_dir / "pmkid-live.pcapng"
            workspace_manager.download_atomic(remote_pcapng, live, cancel_event)
            _analysis, pairs = analyze_handshake_cap(str(live))
        except Exception:
            return False
        try:
            have = {ap.upper() for (ap, _sta) in convertible_pairs(pairs)}
        except Exception:
            return False
        return all(str(bssid).upper() in have for bssid in filtered_bssids)

    def _remote_file_size(self, remote_path, cancel_event):
        """读远端文件字节数，文件不存在或读失败返回 None，不抛异常。"""

        try:
            result = self.command_runner.run(
                "pmkid_file_size",
                f"stat -c %s {quote_argument(str(remote_path))} 2>/dev/null",
                timeout=8,
                cancel_event=cancel_event,
            )
        except Exception:
            return None
        if result.cancelled or result.exit_code != 0:
            return None
        try:
            return max(0, int((result.stdout or "").strip().split()[0]))
        except (TypeError, ValueError, IndexError):
            return None

    def _probe_startup(
        self, monitor_interface, session_id, workspace, workspace_manager, cancel_event,
        active_beacon=False, recover_monitor=None,
    ):
        """空跑 hcxdumptool 约 6 秒做启动自检，抓出真实初始化报错。

        自检与正式抓包用完全相同的参数（含 --active_beacon 开关状态），
        只是输出写 /dev/null。6 秒还活着说明初始化通过，停掉探针继续正式抓包；
        提前退出则把远端日志原文抛出来，不再用笼统结论掩盖。探针用独立会话键
        登记，不污染正式任务句柄。recover_monitor 是可选的无参数可调用对象，
        返回 (是否恢复, 说明)：仅当复核确认 M 接口丢失或被关闭时才调用一次并
        重跑自检，工具自身初始化失败绝不重试，避免掩盖驱动报错。
        """

        recovered = False
        while True:
            try:
                self._probe_once(
                    monitor_interface, session_id, workspace, workspace_manager, cancel_event,
                    active_beacon,
                )
                return
            except _WextInitializationError:
                raise
            except RuntimeError as exc:
                if cancel_event is not None and cancel_event.is_set():
                    raise
                if recovered or recover_monitor is None:
                    raise
                if not self._monitor_recoverable(monitor_interface, cancel_event):
                    raise
                try:
                    ok, note = recover_monitor()
                except Exception:
                    raise
                if not ok:
                    raise RuntimeError(f"{exc}；M 接口自动恢复失败：{note}") from exc
                recovered = True

    def _monitor_recoverable(self, monitor_interface, cancel_event):
        """自检失败时复核 M 接口是否丢失或被关闭，是才值得恢复重试。

        复核本身失败返回 False，原错误优先上报，不污染诊断。
        """

        try:
            status = read_monitor_status(
                self.command_runner, monitor_interface, cancel_event
            )
        except Exception:
            return False
        return status in ("down", "missing")

    def _probe_once(
        self, monitor_interface, session_id, workspace, workspace_manager, cancel_event,
        active_beacon,
    ):
        """单次启动自检，提前退出直接抛错，由 _probe_startup 决定是否恢复重试。"""

        command = (
            "hcxdumptool "
            f"-i {quote_argument(monitor_interface)} -o /dev/null "
            + ("--active_beacon " if active_beacon else "")
            + "--enable_status=15"
        )
        handle = self.process_manager.start(
            "hcxdumptool",
            command,
            f"{session_id}-probe",
            str(workspace.remote_dir),
            cancel_event,
        )
        alive = False
        try:
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("PMKID 抓包已取消。")
                if not self.process_manager.is_running(handle, cancel_event):
                    detail = self.process_manager.early_exit_detail(handle, cancel_event)
                    diag_name = ""
                    if cancel_event is None or not cancel_event.is_set():
                        # 必须在停止探针和恢复接口前留存现场；诊断失败不能覆盖启动原错。
                        try:
                            diag_name = collect_tool_failure_diagnostics(
                                self.command_runner, workspace, workspace_manager,
                                "hcxdumptool", cancel_event,
                                tool_log=detail,
                            )
                        except Exception:
                            diag_name = ""
                    error_type = RuntimeError
                    explanation = ""
                    if "failed to detect wlan interface" in (detail or "").casefold():
                        # 6.2.4 在保存接口状态前调用 SIOCGIWNAME；退出清理可导致 DOWN
                        # 和 old flags 的 No such device，不能据此恢复接口并重跑工具。
                        error_type = _WextInitializationError
                        explanation = (
                            "路由器端 hcxdumptool 与当前 OpenWrt 固件/无线驱动的无线 API "
                            "兼容性问题：旧式 WEXT API（SIOCGIWNAME）初始化失败，已停止自动重试。"
                            "失败发生在路由器端工具启动阶段，不是 Windows/WinBox 的结果转换失败。"
                            "请使用与当前固件、无线驱动匹配的官方工具包；若无可用的兼容包，"
                            "请改用官方支持且已验证工具与固件兼容的路由器环境。"
                            "WinBox 作为通用控制端，不提供按设备定制编译的依赖，也不要求用户逐台编译。"
                            "此报错不能单独证明缺少某项内核配置。"
                            "随后接口 DOWN 或恢复 old flags 时的 No such device "
                            "可能是工具退出清理的后续错误，不能据此认定驱动崩溃或整台路由器不具备抓包能力。"
                        )
                    raise error_type(
                        explanation + "hcxdumptool 启动自检失败，远端报错原文："
                        + (detail or "（无远端日志）")
                        + ("；无线诊断已一并保留。" if diag_name else "")
                    )
                time.sleep(0.5)
            alive = True
        finally:
            try:
                self.process_manager.stop(handle, cancel_event)
            except Exception as exc:
                if alive:
                    raise RuntimeError(f"自检通过但探针进程停不掉：{exc}") from exc
        return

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
