"""OpenWrt 全局和过滤 PMKID 任务接口。"""

import time
import sys
from dataclasses import dataclass
from pathlib import PurePosixPath

from modules.capture_services.openwrt.command_builder import normalize_bssid, quote_argument
from modules.capture_services.openwrt.device_probe import (
    monitor_lost_note,
    read_monitor_status,
)
from modules.capture_services.openwrt.result_converter import analyze_handshake_cap, convertible_pairs
from modules.capture_services.openwrt.models import CaptureCleanupError
from modules.capture_services.openwrt.hcx_capabilities import (
    HcxCompatibilityError, hcx_capture_command, read_hcx_capabilities,
)
from modules.capture_services.openwrt.hcx_filter import capture_filter, filter_text, normalize_targets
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
    completed_bssids: tuple = ()


@dataclass(frozen=True)
class PmkidCaptureUpdate:
    """PMKID worker 发送给主线程的有限时长进度。"""

    elapsed: int
    total: int


class _WextInitializationError(RuntimeError):
    """工具旧式 WEXT 初始化失败，禁止按退出后的接口状态重试。"""


@dataclass(frozen=True)
class PmkidPlan:
    """单次探测计划，绑定执行器、连接实例、会话和完整用户选择。"""

    capabilities: object
    runner: object
    connection: object
    session_id: str
    band: str
    active_beacon: bool
    targets: tuple
    bpf_text: str

    def validate(self, runner, session_id, band, active_beacon, targets):
        """在写文件或启动前拒绝跨任务、跨连接及选择变化，不执行网络操作。"""

        connection = getattr(getattr(runner, "ssh_client", None), "_client", None)
        if (runner is not self.runner or connection is not self.connection
                or (session_id, band, active_beacon, targets)
                != (self.session_id, self.band, self.active_beacon, self.targets)):
            raise HcxCompatibilityError("PMKID 能力计划与本次会话或目标不一致，请重新启动任务。")


class OpenWrtPmkidCapture:
    """执行版本准入后的采集；主动 beacon 仅在当次已确认且语义可保证时使用。"""

    def __init__(self, command_runner, process_manager):
        self.command_runner = command_runner
        self.process_manager = process_manager

    def prepare(self, band, active_beacon, selected_bssids, cancel_event=None, *, session_id=""):
        """每个任务开始前读取一次实际能力，返回仅供本任务自检/采集共用的参数。"""

        targets = normalize_targets(selected_bssids)
        if type(active_beacon) is not bool:
            raise ValueError("PMKID 主动开关必须是布尔值，请重新保存设置。")
        connection = getattr(getattr(self.command_runner, "ssh_client", None), "_client", None)
        capabilities = read_hcx_capabilities(self.command_runner, cancel_event)
        capabilities.capture_options(band, active_beacon, bool(targets), "capture.bpf")
        bpf_text = filter_text(capture_filter(
            targets, legacy_624=capabilities.version == "6.2.4", collect_requests=active_beacon,
        ), capabilities.version)
        plan = PmkidPlan(capabilities, self.command_runner, connection, session_id,
                         band, active_beacon, targets, bpf_text)
        plan.validate(self.command_runner, session_id, band, active_beacon, targets)
        return plan

    def _plan_options(self, plan, workspace, workspace_manager, cancel_event):
        """把纯计划的 BPF 写到当前任务目录；上传失败/取消不能启动工具。"""

        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("PMKID 抓包已取消。")
        remote_filter = None
        if plan.bpf_text:
            local_filter = workspace.local_dir / "capture.bpf"
            remote_filter = PurePosixPath(workspace.remote_dir) / "capture.bpf"
            local_filter.write_text(plan.bpf_text, encoding="ascii")
            workspace_manager.upload_atomic(local_filter, remote_filter, cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("PMKID 抓包已取消。")
        plan.validate(self.command_runner, plan.session_id, plan.band, plan.active_beacon, plan.targets)
        return plan.capabilities.capture_options(plan.band, plan.active_beacon, bool(plan.targets), remote_filter)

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
        *,
        band="2.4G",
        command_options=None,
    ):
        """采集限定时间的原始 PCAPNG，并按需要上传 BSSID 过滤列表。

        先核对工具 API 与用户选择，不支持的主动/过滤组合明确拒绝，不回退。
        command_options 仅由同任务 prepare 生成，不从配置或历史快照读取。
        过滤模式只接收用户已在共享表中选择的 BSSID。recover_monitor 透传给启动
        自检（M 接口丢失或被关闭时重建一次并重跑自检）。返回原始包路径，转换为
        22000 留给独立转换器处理，转换失败也绝不删除该原始包。
        """

        duration = max(5, min(int(seconds), 3600))
        filtered_bssids = normalize_targets(selected_bssids)
        if command_options is None:
            command_options = self.prepare(band, active_beacon, filtered_bssids, cancel_event, session_id=session_id)
        if not isinstance(command_options, PmkidPlan):
            raise HcxCompatibilityError("PMKID 必须使用本次能力计划，不能传入任意命令参数。")
        command_options.validate(self.command_runner, session_id, band, active_beacon, filtered_bssids)
        command_options = self._plan_options(command_options, workspace, workspace_manager, cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("PMKID 抓包已取消。")
        self._verify_monitor(monitor_interface, cancel_event)
        # 启动自检：空跑约 6 秒，hcxdumptool 初始化失败会立刻退出，
        # 把远端日志原文带回来再定是驱动、接口还是参数问题。
        self._probe_startup(
            monitor_interface, session_id, workspace, workspace_manager, cancel_event, active_beacon,
            recover_monitor, command_options=command_options,
        )
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("PMKID 抓包已取消。")
        remote_pcapng = PurePosixPath(workspace.remote_dir) / "pmkid.pcapng"
        command = hcx_capture_command(monitor_interface, remote_pcapng, command_options)
        handle = self.process_manager.start(
            "hcxdumptool",
            command,
            session_id,
            str(workspace.remote_dir),
            cancel_event,
            # 看门狗：SSH 中死没人来停时，超时后进程自杀，不无限写盘撑爆 /tmp。
            max_runtime=max(600, duration + 300),
        )
        # 无新数据超时只说明本任务文件未增长，不能推断空域或内容已完成；
        # 0 表示关闭该功能。计时从首次见到非零文件开始，从未有数据则跑满全程。
        idle_limit = max(0, min(int(idle_timeout or 0), 3600))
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
                if not self.process_manager.is_running(handle, cancel_event):
                    detail = self.process_manager.early_exit_detail(handle, cancel_event)
                    diag_name = collect_tool_failure_diagnostics(
                        self.command_runner, workspace, workspace_manager, "hcxdumptool", cancel_event,
                    )
                    raise RuntimeError(
                        "hcxdumptool 在抓包完成前意外退出，请检查路由器无线驱动和工具版本。"
                        + (f"远端日志末尾：{detail}" if detail else "")
                        + monitor_lost_note(self.command_runner, monitor_interface, cancel_event)
                        + ("；无线诊断已一并保留。" if diag_name else "")
                    )
                if idle_limit > 0 and now >= size_check_at:
                    size = self._remote_file_size(remote_pcapng, cancel_event)
                    if size is not None and size > 0:
                        if size != last_size:
                            last_size = size
                            idle_since = now
                        elif idle_since is not None and now - idle_since >= idle_limit:
                            finished_early = True
                            early_reason = "无进展：本任务包文件达到无新数据超时，提前结束；是否有效以内容分析为准。"
                            break
                    else:
                        last_size, idle_since = -1, None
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
                elapsed = min(duration, int(time.monotonic() - started))
                if progress_callback is not None and elapsed != last_second:
                    progress_callback(PmkidCaptureUpdate(elapsed, duration))
                    last_second = elapsed
                time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
        finally:
            primary_error = sys.exc_info()[1]
            try:
                self.process_manager.stop(handle)
            except Exception as exc:
                note = f"停止本任务抓包进程失败：{exc}"
                raise CaptureCleanupError(
                    f"{primary_error}；{note}" if primary_error else note, (note,),
                ) from exc
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("PMKID 抓包已取消。")
        exists = self.command_runner.run(
            "verify_pmkid_pcapng",
            f"test -s {quote_argument(str(remote_pcapng))}",
            timeout=8,
            cancel_event=cancel_event,
        )
        if exists.cancelled or (cancel_event is not None and cancel_event.is_set()):
            raise RuntimeError("PMKID 抓包已取消。")
        if exists.timed_out:
            raise RuntimeError("检查 PMKID 原始文件超时，请检查设备连接。")
        if exists.exit_code != 0:
            raise RuntimeError("PMKID 抓包没有生成原始 PCAPNG，请确认目标频段和无线驱动支持。")
        local_pcapng = workspace.local_dir / "pmkid.pcapng"
        workspace_manager.download_atomic(remote_pcapng, local_pcapng, cancel_event)
        if progress_callback is not None:
            progress_callback(PmkidCaptureUpdate(duration, duration))
        return PmkidCaptureResult(
            str(local_pcapng), filtered_bssids,
            finished_early=finished_early, early_reason=early_reason,
        )

    def _all_filtered_done(
        self, workspace, workspace_manager, remote_pcapng, filtered_bssids, cancel_event
    ):
        """检查选中目标是否全部已有可跑包组合；传输/执行错误直接交给任务处理。

        下载当前快照到本地临时文件再分析；远端增长中文件读到的是某一时刻快照，
        解析器可处理截断，失败不中断任务。
        """

        # 文件尚未产生不算传输失败，继续原有等待；执行/连接异常则上报。
        if not self._remote_file_size(remote_pcapng, cancel_event):
            return False
        live = workspace.local_dir / "pmkid-live.pcapng"
        workspace_manager.download_atomic(remote_pcapng, live, cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("PMKID 抓包已取消。")
        _analysis, pairs = analyze_handshake_cap(str(live))
        have = {ap.upper() for (ap, _sta) in convertible_pairs(pairs)}
        return all(str(bssid).upper() in have for bssid in filtered_bssids)

    def _remote_file_size(self, remote_path, cancel_event):
        """读远端文件字节数；缺失/不可解析返回 None，执行错误和取消必须上报。"""

        result = self.command_runner.run(
            "pmkid_file_size",
            f"stat -c %s {quote_argument(str(remote_path))} 2>/dev/null",
            timeout=8,
            cancel_event=cancel_event,
        )
        if result.cancelled or (cancel_event is not None and cancel_event.is_set()):
            raise RuntimeError("PMKID 抓包已取消。")
        if result.timed_out:
            raise RuntimeError("读取 PMKID 包文件大小超时，请检查连接和设备状态。")
        if result.exit_code != 0:
            return None
        try:
            return max(0, int((result.stdout or "").strip().split()[0]))
        except (TypeError, ValueError, IndexError):
            return None

    def _probe_startup(
        self, monitor_interface, session_id, workspace, workspace_manager, cancel_event,
        active_beacon=False, recover_monitor=None, *, command_options=None,
    ):
        """空跑 hcxdumptool 约 6 秒做启动自检，抓出真实初始化报错。

        自检与正式抓包用完全相同的已核实参数，
        只是输出写 /dev/null。6 秒还活着说明初始化通过，停掉探针继续正式抓包；
        提前退出则把远端日志原文抛出来，不再用笼统结论掩盖。探针用独立会话键
        登记，不污染正式任务句柄。recover_monitor 是可选的无参数可调用对象，
        返回 (是否恢复, 说明)：仅当复核确认 M 接口丢失或被关闭时才调用一次并
        重跑自检，工具自身初始化失败绝不重试，避免掩盖驱动报错。
        """

        if command_options is None:
            plan = self.prepare("2.4G", active_beacon, (), cancel_event, session_id=session_id)
            command_options = self._plan_options(plan, workspace, workspace_manager, cancel_event)
        recovered = False
        while True:
            try:
                self._probe_once(
                    monitor_interface, session_id, workspace, workspace_manager, cancel_event,
                    command_options,
                )
                return
            except (_WextInitializationError, CaptureCleanupError):
                raise
            except RuntimeError as exc:
                if cancel_event is not None and cancel_event.is_set():
                    raise
                if any(marker in str(exc).casefold() for marker in (
                    "unrecognized option", "unknown option", "invalid option",
                    "invalid argument", "bpf", "filter", "must be", "only allowed",
                )):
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
        command_options,
    ):
        """单次启动自检，提前退出直接抛错，由 _probe_startup 决定是否恢复重试。"""

        command = hcx_capture_command(monitor_interface, "/dev/null", command_options)
        handle = self.process_manager.start(
            "hcxdumptool",
            command,
            f"{session_id}-probe",
            str(workspace.remote_dir),
            cancel_event,
            # 探针窗口仅 6 秒，看门狗纯防 SSH 中死后残留。
            max_runtime=120,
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
            primary_error = sys.exc_info()[1]
            try:
                self.process_manager.stop(handle)
            except Exception as exc:
                note = f"探针进程停止失败：{exc}"
                raise CaptureCleanupError(
                    f"{primary_error}；{note}" if primary_error else note, (note,),
                ) from exc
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
