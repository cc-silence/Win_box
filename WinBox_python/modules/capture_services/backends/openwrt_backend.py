"""OpenWrt 远程抓包后端骨架。"""

import ipaddress
import json
import re
import shutil
import time
from dataclasses import dataclass, replace
from pathlib import Path

from modules.capture_services.backends.base import CaptureBackend, CaptureBackendError
from modules.capture_services.openwrt.command_builder import quote_argument
from modules.capture_services.openwrt.command_runner import OpenWrtCommandRunner
from modules.capture_services.openwrt.dependency_manager import OpenWrtDependencyManager
from modules.capture_services.openwrt.device_probe import OpenWrtDeviceProbe
from modules.capture_services.openwrt.device_probe import read_iface_types, read_iwdev_complete
from modules.capture_services.openwrt.device_probe import sta_link_down
from modules.capture_services.openwrt.handshake_capture import OpenWrtHandshakeCapture
from modules.capture_services.openwrt.handshake_capture import HandshakeCaptureResult, HandshakeCaptureUpdate
from modules.capture_services.openwrt.models import (
    AccessPointInfo,
    CaptureCleanupError,
    CaptureTaskType,
    OpenWrtConnectionResult,
    OpenWrtSessionSnapshot,
)
from modules.capture_services.privacy_mask import mask_target
from modules.capture_services.openwrt.session_journal import SessionJournal
from modules.capture_services.openwrt.offline_package_repository import OfflinePackageRepository
from modules.capture_services.openwrt.password_verification import OpenWrtPasswordVerifier
from modules.capture_services.openwrt.password_verification import PasswordVerifyCancelled
from modules.capture_services.openwrt.password_reporting import PasswordVerificationReporter
from modules.capture_services.openwrt.pmkid_capture import OpenWrtPmkidCapture
from modules.capture_services.openwrt.radio_session import OpenWrtRadioSession
from modules.capture_services.openwrt.radio_policy import IdleRadioUnavailable, require_idle_phy
from modules.capture_services.openwrt.radio_takeover import OpenWrtRadioTakeover
from modules.capture_services.openwrt.result_converter import finalize_result_file, safe_result_stem
from modules.capture_services.openwrt.result_converter import converted_output_dir
from modules.capture_services.openwrt.result_converter import unique_result_path, write_22000
from modules.capture_services.openwrt.result_converter import write_hccapx
from modules.capture_services.openwrt.result_converter import analyze_handshake_cap, convertible_pairs
from modules.capture_services.openwrt.result_converter import CONVERTIBLE_VERDICTS as _CONVERTIBLE_VERDICTS
from modules.capture_services.openwrt.command_builder import normalize_bssid
from modules.capture_services.openwrt.hcx_filter import normalize_targets
from modules.capture_services.openwrt.wireless_diagnostics import (
    collect_tool_failure_diagnostics,
)
from modules.capture_services.openwrt.remote_process import RemoteProcessManager
from modules.capture_services.openwrt.result_converter import CaptureResultConverter
from modules.capture_services.openwrt.ssh_client import OpenWrtSshClient
from modules.capture_services.openwrt.ssh_client import HostKeyChangedError
from modules.capture_services.openwrt.ssh_client import HostKeyConfirmationRequired
from modules.capture_services.openwrt.wifi_scanner import OpenWrtWifiScanner
from modules.capture_services.openwrt.wps_capture import OpenWrtWpsCapture
from modules.capture_services.openwrt.wps_capture import WpsTargetResult
from modules.capture_services.openwrt.workspace import CaptureWorkspaceFactory, CaptureWorkspaceManager
from modules.capture_services.openwrt.workspace import local_session_root


def _channel_matches_band(channel, band):
    """判断单个信道整数归属 2.4G 或 5G 频段；信道未知时返回 False。"""

    try:
        channel = int(channel or 0)
    except (TypeError, ValueError):
        return False
    if channel <= 0:
        return False
    if band == "2.4G":
        return channel <= 14
    return channel > 14


def _parse_phy_frequency(line):
    """从 iw phy 频率行提取中心频率 MHz；无法识别时返回 None。

    标准输出形如 "* 2412 MHz [1] (30.0 dBm)"，其中 MHz 紧跟在频率数字之后。
    """

    match = re.search(r"(?<!\d)(\d{3,5})\s*MHz", line)
    return int(match.group(1)) if match else None


# 多目标定向任务最多循环轮数；每轮跳过已出可跑包结论的目标。
_MAX_HANDSHAKE_ROUNDS = 3


def _maybe_drop_raw_cap(final_path, verdict, hc_path, settings):
    """“保留原始”关闭时删除无用原始 CAP，只留转换产物。

    参数：final_path 是已落盘的原始包；verdict 是解析结论；hc_path 是已生成的
    转换产物（22000 或 HCCAPX，为空表示没生成）；settings 是任务配置。返回应记入
    结果的 CAP 路径：删除成功返回空串。可跑包结论在转换产物齐全时删原始；无法解析
    的包按用户要求也不保留（开关默认开，此时仍保留）。转换产物缺失、有且仅有的
    证据一定保留；删除失败同样保留，避免静默丢失。
    """

    if bool((settings or {}).get("keep_raw_capture", True)):
        return str(final_path)
    if verdict in _CONVERTIBLE_VERDICTS and not hc_path:
        return str(final_path)
    if verdict not in _CONVERTIBLE_VERDICTS and verdict != "unknown":
        return str(final_path)
    try:
        Path(str(final_path)).unlink()
    except OSError:
        return str(final_path)
    return ""


def _convert_handshake_products(final_path, target, local_root, stem, verdict, settings):
    """可跑包结论的转换产物：22000（尊重开关）加 HCCAPX（兼容格式同步生成）。

    参数：final_path 是已落盘原始 CAP；target 是目标；local_root 是输出根目录；
    stem 是安全文件名词干；verdict 是解析结论；settings 是任务配置。
    返回 (hc22000_path, hc22000_note, hccapx_path, hccapx_note)；单项失败只记因
    不抛错。HCCAPX 只有 M1+M2 配对成功才写得出，纯 PMKID 会记因跳过。
    """

    hc_path, hc_note, hcx_path, hcx_note = "", "", "", ""
    if verdict not in _CONVERTIBLE_VERDICTS:
        return hc_path, hc_note, hcx_path, hcx_note
    if not bool((settings or {}).get("generate_22000", True)):
        hc_note = "22000 开关已关闭，未生成。"
    else:
        try:
            out22000 = unique_result_path(converted_output_dir(local_root), stem, ".22000")
            write_22000(str(final_path), target.ssid, target.bssid, out22000)
            hc_path = str(out22000)
        except Exception as exc:
            hc_note = f"22000 未生成：{exc}"
    try:
        out_hcx = unique_result_path(converted_output_dir(local_root), stem, ".hccapx")
        write_hccapx(str(final_path), target.ssid, target.bssid, out_hcx)
        hcx_path = str(out_hcx)
    except Exception as exc:
        hcx_note = f"HCCAPX 未生成：{exc}"
    return hc_path, hc_note, hcx_path, hcx_note


def _ordered_results(latest, order):
    """按原始目标顺序返回每目标最新一条结局；中断时未尝试的目标没有条目。"""

    return tuple(latest[bssid] for bssid in order if bssid in latest)


def _resolve_max_rounds(settings):
    """从配置读取多目标轮数上限；勾选无限返回 None（直到手动停止或全部完成）。

    数字非法时回退默认 3 轮，保证执行器永远有明确上限或明确的无限语义。
    """

    try:
        source = dict(settings or {})
    except (TypeError, ValueError):
        source = {}
    if source.get("handshake_rounds_infinite"):
        return None
    try:
        return max(1, min(int(source.get("handshake_rounds", _MAX_HANDSHAKE_ROUNDS)), 99))
    except (TypeError, ValueError):
        return _MAX_HANDSHAKE_ROUNDS


def _mask_name(settings, ssid, bssid):
    """按任务配置隐私开关掩码组合显示名；配置缺省不断任务。"""
    source = settings if isinstance(settings, dict) else {}
    return mask_target(
        ssid, bssid,
        source.get("mask_ssid_column", False),
        source.get("mask_bssid_column", False),
    )


def _mask_on(settings, which):
    """读任务配置的单列掩码开关；缺省为关。"""
    source = settings if isinstance(settings, dict) else {}
    key = "mask_ssid_column" if which == "ssid" else "mask_bssid_column"
    return bool(source.get(key, False))


def _emit_target_message(message_callback, entry, mask_ssid=False, mask_bssid=False):
    """把单个目标结局转成信息窗一条播报，级别按结论确定性区分。

    不传 message_callback 时直接跳过，保持与旧调用完全兼容。
    """
    if message_callback is None:
        return
    name = mask_target(entry.target.ssid, entry.target.bssid, mask_ssid, mask_bssid)
    result = entry.result
    if result is None:
        text = f"{name}：{entry.error or '本次未能完成。'}"
        level = "error"
    elif result.verdict in _CONVERTIBLE_VERDICTS:
        text = f"{name}：{result.verdict_detail}"
        level = "success"
    elif result.verdict == "none":
        text = f"{name}：{result.verdict_detail or '无有效结果，未保留文件。'}"
        level = "warning"
    elif result.verdict == "partial":
        text = f"{name}：{result.verdict_detail}"
        level = "warning"
    else:
        text = f"{name}：{result.verdict_detail}"
        level = "info"
    message_callback(text, level)


class _BatchInterrupted(Exception):
    """批量任务被取消或 SSH 中断时的内部控制流，已完成部分保留。"""

    def __init__(self, note, status="cancelled", cleanup_errors=()):
        super().__init__(note)
        self.status = status
        self.cleanup_errors = tuple(cleanup_errors)


@dataclass(frozen=True)
class HandshakeTargetResult:
    """单个目标在本批次中的结局：成功时 result 有效，失败时 error 说明原因。"""

    target: AccessPointInfo
    result: HandshakeCaptureResult | None = None
    error: str = ""
    error_code: str = ""
    cleanup_errors: tuple = ()
    stop_reason: str = ""


@dataclass(frozen=True)
class HandshakeBatchResult:
    """一批次多目标定向任务的汇总。

    cancelled 仅表示取消；status 区分 completed/cancelled/disconnected/failed/
    idle_radio_unavailable。cleanup_errors 与主体结局并存，retained_results 保留前轮
    已落地文件；results 是各目标最后结局，清理失败也不能覆盖这些结果。
    """

    cancelled: bool
    results: tuple
    note: str = ""
    status: str = "completed"
    cleanup_errors: tuple = ()
    retained_results: tuple = ()


def _emit_wps_message(message_callback, entry, mask_ssid=False, mask_bssid=False):
    """把单个目标的 Pin 结局转成信息窗播报，绝不携带 PIN 与密码内容。

    不传 message_callback 时直接跳过。成功只报结果文件路径。
    """

    if message_callback is None:
        return
    name = mask_target(entry.ssid, entry.bssid, mask_ssid, mask_bssid)
    if entry.psk_ok:
        message_callback(f"{name}：已 Pin 出密码并写入：{entry.result_file}。", "success")
    elif entry.pin_ok:
        message_callback(f"{name}：仅拿到 PIN，已写入：{entry.result_file}。", "success")
    elif entry.tried_seconds:
        message_callback(f"{name}：跑了 {entry.tried_seconds} 秒，未拿到 PIN。" + (entry.note or ""), "warning")
    else:
        message_callback(f"{name}：{entry.note or '未能 Pin。'}", "warning")


def _fail_with_site(exc, workspace):
    """把本地会话现场目录附到失败信息中；该目录失败时保留、成功时清理。"""
    try:
        site = str(workspace.local_dir)
    except Exception:
        return exc
    text = str(exc)
    if site and site not in text:
        if isinstance(exc, CaptureCleanupError):
            return CaptureCleanupError(f"{text}；本次现场保留在：{site}。", exc.cleanup_errors)
        return RuntimeError(f"{text}；本次现场保留在：{site}。")
    return exc


# 传输层已死的典型签名：异常瞬间 is_active() 可能还没翻转，不能只看连接状态，
# 见到这些直接判连接已断开，避免英文原文捅到界面。
_LOST_SOCKET_MARKERS = (
    "socket is closed",
    "socket exception",
    "connection reset",
    "broken pipe",
    "connection aborted",
    "session not active",
    "transport is closed",
    "channel closed",
    "no existing session",
)


def _ssh_lost_error(ssh_client, exc):
    """SSH 已断开时把级联报错翻译成明确结论，附带原始错误；连接正常则原样返回。"""

    try:
        connected = ssh_client.connected
    except Exception:
        connected = True
    text = f"{type(exc).__name__}: {exc}".lower()
    if connected and not any(marker in text for marker in _LOST_SOCKET_MARKERS):
        return exc
    note = f"OpenWrt SSH 连接已断开，任务被迫中断。请到“路由器登录”重新登录后再重试。（原错误：{exc}）。"
    return CaptureCleanupError(note, exc.cleanup_errors) if isinstance(exc, CaptureCleanupError) else RuntimeError(note)


class OpenWrtCaptureBackend(CaptureBackend):
    """定义 OpenWrt 远程抓包执行边界并校验连接配置。

    当前架构阶段不发起 SSH，也不修改路由器。后续 SSH、设备探测、远程 PID、配置
    备份恢复和 SFTP 下载都必须封装在此后端及其同目录协作者中，页面只传普通字典。
    """

    key = "openwrt"

    def __init__(self):
        self._running = False
        self.snapshot = OpenWrtSessionSnapshot.initial()
        self.ssh_client = OpenWrtSshClient()
        self.command_runner = OpenWrtCommandRunner(self.ssh_client)
        self.process_manager = RemoteProcessManager(self.command_runner)
        self.device_probe = OpenWrtDeviceProbe(self.command_runner)
        self.dependency_manager = OpenWrtDependencyManager(self.command_runner)
        self.radio_session = OpenWrtRadioSession(self.command_runner)
        self.radio_takeover = OpenWrtRadioTakeover(self.command_runner)
        self.workspace_manager = CaptureWorkspaceManager(self.ssh_client, self.command_runner)
        self.wifi_scanner = OpenWrtWifiScanner(self.command_runner, self.process_manager)
        self.pmkid_capture = OpenWrtPmkidCapture(self.command_runner, self.process_manager)
        self.handshake_capture = OpenWrtHandshakeCapture(self.command_runner, self.process_manager)
        self.wps_capture = OpenWrtWpsCapture(self.command_runner, self.process_manager)
        self.password_verifier = OpenWrtPasswordVerifier(self.command_runner)
        self.result_converter = CaptureResultConverter()
        self.offline_packages = OfflinePackageRepository()
        # 信号清单推送回调，由常驻服务装配（抓包 worker 在接管/恢复后顺手刷新
        # 信号页）。默认 None 即关闭，不影响任何抓包流程。
        self.signal_refresh_callback = None

    def _notify_signal_changed(self, cancel_event):
        """接管/恢复后推一次信号清单；任何失败都静默，保证抓包主体不受影响。"""
        callback = self.signal_refresh_callback
        if callback is None:
            return
        try:
            callback(cancel_event)
        except Exception:
            pass

    @staticmethod
    def validate_settings(settings):
        """校验 OpenWrt 地址、端口和用户。

        参数：settings 是配置管理器标准化后的 openwrt 字典。
        返回值：标准化后的 host、port、user 字典。
        副作用：无，不连接网络。主机名允许使用域名，IP 地址会额外做格式确认。
        """

        host = str(settings.get("host", "")).strip()
        user = str(settings.get("user", "")).strip()
        try:
            port = int(settings.get("port", 22))
        except (TypeError, ValueError) as exc:
            raise CaptureBackendError("SSH 端口必须是 1 到 65535 之间的数字。") from exc
        if not host:
            raise CaptureBackendError("请填写 OpenWrt 的 IP 地址或主机名。")
        if not user:
            raise CaptureBackendError("请填写 OpenWrt 的 SSH 用户名。")
        if not 1 <= port <= 65535:
            raise CaptureBackendError("SSH 端口必须是 1 到 65535 之间的数字。")
        if all(char.isdigit() or char in ".:" for char in host):
            try:
                ipaddress.ip_address(host)
            except ValueError as exc:
                raise CaptureBackendError(f"OpenWrt IP 地址格式不正确：{host}") from exc
        return {"host": host, "port": port, "user": user}

    def set_access_points(self, access_points):
        """替换共享 AP 快照；只更新内存模型，不执行扫描或远端命令。"""

        self.snapshot = replace(self.snapshot, access_points=tuple(access_points))
        return self.snapshot

    def set_selected_bssids(self, bssids):
        """按 BSSID 更新 AP 选择状态，供多个动作共用同一目标集合。"""

        selected = {str(value).upper() for value in bssids}
        points = tuple(
            point.with_selected(point.bssid.upper() in selected)
            for point in self.snapshot.access_points
        )
        return self.set_access_points(points)

    def connect(self, settings, password, expected_fingerprint="", cancel_event=None):
        """建立 SSH，随后执行设备、SFTP 和依赖只读探测。

        参数：settings 是标准化 OpenWrt 配置；password 仅用于本次认证；expected_fingerprint
        是已保存或刚确认的 SHA256 指纹。返回 OpenWrtConnectionResult。
        副作用：建立 SSH/SFTP并执行只读命令；失败时关闭已创建连接，不修改路由器配置。
        """

        normalized = self.validate_settings(settings)
        self.ssh_client.configure(
            normalized["host"],
            normalized["port"],
            normalized["user"],
        )
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("OpenWrt 登录已取消。")
        try:
            key_info = self.ssh_client.connect(
                password=password,
                expected_fingerprint=expected_fingerprint,
                timeout=15,
                auth_method=settings.get("auth_method", "password"),
                private_key_path=settings.get("private_key_path", ""),
            )
        except HostKeyConfirmationRequired as exc:
            return OpenWrtConnectionResult(
                status="fingerprint_required",
                detail="首次连接此设备，需要确认 SSH 主机指纹。",
                fingerprint=exc.fingerprint,
                key_type=exc.key_type,
            )
        except HostKeyChangedError as exc:
            return OpenWrtConnectionResult(
                status="fingerprint_changed",
                detail="已保存的 SSH 主机指纹与当前设备不一致，需要确认是否为你的设备。",
                fingerprint=exc.actual_fingerprint,
                key_type=exc.key_type,
                expected_fingerprint=exc.expected_fingerprint,
            )
        try:
            device = self.device_probe.probe(cancel_event)
            try:
                self.ssh_client.open_sftp(timeout=10, cancel_event=cancel_event)
                sftp_available = True
            except Exception:
                # SFTP 缺失不影响基本 SSH 登录和设备探测，只禁用文件同步相关功能。
                if not self.ssh_client.connected:
                    raise
                sftp_available = False
            device = replace(device, sftp_available=sftp_available)
            dependencies = self.dependency_manager.check(
                settings.get("enabled_features", {}),
                sftp_available,
                cancel_event,
            )
            package_match = self.offline_packages.match_device(device)
            if not package_match.matched:
                # 离线套装缺失不是 SSH 失败。登录仍成功，但在依赖状态中留下明确说明，
                # 后续安装按钮据此保持不可安装，避免在线临时下载或猜架构。
                dependencies = tuple(
                    replace(item, detail=package_match.reason)
                    if item.state.value == "missing" and item.missing_packages
                    else item
                    for item in dependencies
                )
            reaped = self.radio_session.reap_stale_monitors(cancel_event)
            detail = "OpenWrt SSH 登录和设备探测完成."
            if reaped > 0:
                detail += f"另清理了{reaped}个残留临时接口。"
            residual_note = self._recycle_remote_residuals(cancel_event)
            if residual_note:
                detail += residual_note
            recover_note = self._recover_crashed_takeovers(cancel_event)
            if recover_note:
                detail += recover_note
            return OpenWrtConnectionResult(
                status="connected",
                detail=detail,
                fingerprint=key_info.fingerprint,
                key_type=key_info.key_type,
                device=device,
                dependencies=dependencies,
            )
        except Exception:
            self.ssh_client.close()
            raise

    def _recycle_remote_residuals(self, cancel_event):
        """清理远端过期会话残留目录，只返回说明文字，不抛异常。

        只删 30 分钟以上没动过的 `/tmp/winbox-capture/*` 与 `/tmp/winbox-pw-*`，
        给同机其他实例的活会话留余量；删了几个不计数，失败静默（下次连接重试）。
        """

        try:
            result = self.command_runner.run(
                "recycle_residual_dirs",
                "find /tmp/winbox-capture -mindepth 1 -maxdepth 1 -mmin +30 "
                "-exec rm -rf {} + 2>/dev/null; "
                "find /tmp -maxdepth 1 -name 'winbox-pw-*' -mmin +30 "
                "-exec rm -rf {} + 2>/dev/null; echo done",
                timeout=30,
                cancel_event=cancel_event,
            )
        except Exception as exc:
            return f"远端残留清理未执行：{exc}"
        if result.cancelled or result.timed_out or result.exit_code != 0:
            return "远端残留清理未完成，下次连接重试。"
        return ""

    def _recover_crashed_takeovers(self, cancel_event):
        """重放本地接管 journal：wifi up 对应 radio 并核对接口回来。

        只处理 10 分钟以上的 journal（新鲜的可能是同机另一实例活会话的）。
        成功删除 journal；失败保留并记因，不阻断登录。返回说明文字。
        """

        from modules.capture_services.openwrt.session_journal import SessionJournal

        try:
            journals = sorted(local_session_root().rglob("takeover-journal*.json"))
        except OSError:
            return ""
        now = time.time()
        recovered = 0
        problems = []
        for path in journals:
            try:
                if now - path.stat().st_mtime < 600:
                    continue
            except OSError:
                continue
            try:
                journal = SessionJournal.from_dict(
                    json.loads(path.read_text(encoding="utf-8", errors="replace"))
                )
            except (OSError, ValueError):
                problems.append(f"{path.name} 无法解析，已保留。")
                continue
            if journal is None or not journal.radio or not journal.interfaces:
                continue
            error = self._recover_single_takeover(journal, cancel_event)
            if error is None:
                recovered += 1
                note = self._audit_recovered_takeover(journal, path, cancel_event)
                if note:
                    problems.append(note)
                try:
                    path.unlink()
                except OSError:
                    pass
            else:
                problems.append(error)
        note = ""
        if recovered:
            note += f"另恢复了{recovered}个异常中断的无线接管。"
        if problems:
            note += "恢复异常：" + "；".join(problems)
        return note

    def _recover_single_takeover(self, journal, cancel_event):
        """恢复单个接管：wifi up 后 30 秒内核对接口名回来，返回错误或 None。"""

        try:
            result = self.command_runner.run(
                "recover_wifi_up",
                f"wifi up {quote_argument(journal.radio)}",
                timeout=60,
                cancel_event=cancel_event,
            )
        except Exception as exc:
            return f"{journal.radio} 恢复命令失败：{exc}"
        if result.cancelled or result.timed_out or result.exit_code != 0:
            return f"{journal.radio} 重新启用失败，请手动执行 `wifi up {journal.radio}`。"
        deadline = time.monotonic() + 30
        while True:
            try:
                phy_interfaces, _channels, _diag = read_iwdev_complete(
                    self.command_runner, "recover_verify_ifaces", cancel_event
                )
            except Exception as exc:
                return f"{journal.radio} 已启用但接口核对失败：{exc}"
            present = set()
            for ifaces in phy_interfaces.values():
                present.update(ifaces)
            missing = [name for name in journal.interfaces if name not in present]
            if not missing:
                return None
            if time.monotonic() >= deadline:
                return (
                    f"{journal.radio} 已启用，但以下接口未回来：{', '.join(missing)}。"
                    f"请手动执行 `wifi up {journal.radio}` 并确认客户端重新上线。"
                )
            time.sleep(2)

    def _audit_recovered_takeover(self, journal, journal_path, cancel_event):
        """崩溃恢复成功后做一次只读自检并落盘取证。

        journal 无 phy 字段，由 radio 序号推导；自检失败按无差异处理，
        返回中文差异说明或空字符串，不影响恢复成功结论。
        """

        if not journal.radio:
            return ""
        from types import SimpleNamespace

        record = SimpleNamespace(
            radio=journal.radio, phy="", interfaces=journal.interfaces
        )
        try:
            note = self.radio_takeover.audit_restore(record, cancel_event)
        except Exception:
            return ""
        if not note:
            return ""
        try:
            (journal_path.parent / "takeover-restore-audit.txt").write_text(
                note + "\n", encoding="utf-8", errors="replace"
            )
        except OSError:
            pass
        return note

    def disconnect(self):
        """关闭 SFTP/SSH并返回初始页面快照，不修改路由器配置。"""

        self.ssh_client.close()
        self._running = False
        self.snapshot = OpenWrtSessionSnapshot.initial()
        return self.snapshot

    def scan_wifi(self, session_id, settings, cancel_event=None, progress_callback=None, message_callback=None):
        """执行单次受控 Wi-Fi 扫描，并在 finally 精确恢复远端临时资源。

        参数：settings 是已保存的普通扫描配置。返回 WifiScanResult。副作用：仅创建和
        删除本任务 monitor/目录，短时运行 airodump-ng；不改 UCI、不重载无线。
        """

        if not self.ssh_client.connected:
            raise RuntimeError("OpenWrt 尚未连接，不能开始 Wi-Fi 扫描。")
        band = "5G" if settings.get("band") == "5G" else "2.4G"
        workspace = CaptureWorkspaceFactory.create(session_id, local_session_root(), "/tmp/winbox-capture")
        self._running = True
        primary_error = None
        try:
            radio = self._find_scan_radio(
                band, cancel_event, idle_radio_only=bool(settings.get("idle_radio_only", False)),
                message_callback=message_callback,
            )
            self.workspace_manager.create(workspace, cancel_event)
            record = self.radio_session.create(
                session_id, radio, band, cancel_event=cancel_event,
                idle_radio_only=bool(settings.get("idle_radio_only", False)),
            )
            return self.wifi_scanner.scan(
                workspace,
                record.interface,
                session_id,
                band,
                settings.get("scan_seconds", 24),
                settings.get("refresh_seconds", 10),
                self.workspace_manager,
                cancel_event,
                progress_callback,
            )
        except Exception as exc:
            primary_error = _ssh_lost_error(self.ssh_client, exc)
            raise _fail_with_site(primary_error, workspace) from exc
        finally:
            self._finish_capture_task(workspace, primary_error)

    def capture_pmkid(
        self,
        session_id,
        settings,
        selected_bssids=(),
        cancel_event=None,
        progress_callback=None,
        message_callback=None,
    ):
        """先按实际工具能力准入，再采集 PMKID 并清理本任务临时资源。

        参数：手动过滤模式由 selected_bssids 指定目标；全局模式传空集合。返回
        PmkidCaptureResult。副作用：创建专属 monitor、运行本任务 hcxdumptool PID、同步
        原始 PCAPNG；beacon 按版本能力与当次确认执行，不发送 deauth，不修改 UCI。settings 中
        allow_radio_takeover 为真且目标频段无空闲 radio 时同样先快照再接管（跳频需要
        信道自由），确认必须由页面层在主线程提前完成。
        """

        if not self.ssh_client.connected:
            raise RuntimeError("OpenWrt 尚未连接，不能开始 PMKID 任务。")
        band = settings.get("band", "2.4G")
        selected_bssids = normalize_targets(selected_bssids)
        mode = settings.get("mode", "filter" if selected_bssids else "global")
        if mode not in {"filter", "global"} or (mode == "filter" and not selected_bssids):
            raise ValueError("PMKID 模式或目标无效，手动过滤必须选择至少一个目标。")
        if mode == "global" and selected_bssids:
            raise ValueError("PMKID 全局模式与所选目标冲突，请重新确认范围。")
        local_root = settings.get("resolved_output_dir")
        if not local_root:
            raise RuntimeError("结果目录无效，请重新选择 Windows 本地保存位置。")
        command_options = self.pmkid_capture.prepare(
            band, settings.get("pmkid_active_beacon", False), selected_bssids, cancel_event,
            session_id=session_id,
        )
        Path(local_root).mkdir(parents=True, exist_ok=True)
        workspace = CaptureWorkspaceFactory.create(session_id, local_session_root(), "/tmp/winbox-capture")
        self._running = True
        primary_error = None
        takeover_record = None
        try:
            phy = self._find_scan_radio(
                band, cancel_event, idle_radio_only=bool(settings.get("idle_radio_only", False)),
                message_callback=message_callback,
            )
            self.workspace_manager.create(workspace, cancel_event)
            takeover_record = self._maybe_takeover(
                workspace, session_id, phy, settings, cancel_event, message_callback=message_callback
            )
            record = self.radio_session.create(
                session_id, phy, band, cancel_event=cancel_event,
                idle_radio_only=bool(settings.get("idle_radio_only", False)),
            )
            result = self.pmkid_capture.capture(
                workspace,
                record.interface,
                session_id,
                settings.get("idle_timeout_seconds", 180) or 180,
                selected_bssids,
                self.workspace_manager,
                cancel_event,
                progress_callback,
                bool(settings.get("pmkid_active_beacon", False)),
                int(settings.get("pmkid_idle_timeout_seconds", 180) or 0),
                lambda: self.radio_session.recover(cancel_event),
                band=band, command_options=command_options,
            )
            final_path = finalize_result_file(
                result.pcapng_path,
                local_root,
                self._pmkid_final_stem(band, session_id, result.filtered_bssids),
                ".pcapng",
            )
            return self._analyze_pmkid_result(result, str(final_path), local_root, settings)
        except Exception as exc:
            primary_error = _ssh_lost_error(self.ssh_client, exc)
            raise _fail_with_site(primary_error, workspace) from exc
        finally:
            self._finish_capture_task(workspace, primary_error, takeover_record)

    def _analyze_pmkid_result(self, result, final_path, local_root, settings):
        """分析 PMKID 原始包并逐 AP 转 22000，返回补齐结论的 PmkidCaptureResult。

        参数 result 是采集结果；final_path 是已落盘原始包；local_root 是输出根
        目录。SSID 按扫描快照查，查不到或隐藏的跳过转换并记因。原始包一定保留
        （PMKID 开关语义），转换失败不影响原始包。
        """

        try:
            analysis, pairs = analyze_handshake_cap(final_path)
        except Exception as exc:
            return replace(
                result,
                pcapng_path=final_path,
                verdict="unknown",
                verdict_detail=f"原始包分析失败，内容尚未验证：{exc}",
            )
        combos = convertible_pairs(pairs)
        if result.filtered_bssids:
            allowed = set(normalize_targets(result.filtered_bssids))
            combos = {key: value for key, value in combos.items() if str(key[0]).upper() in allowed}
        pmkid_count = sum(1 for verdict in combos.values() if verdict == "pmkid")
        ssid_by_bssid = {
            point.bssid.upper(): (point.ssid or "")
            for point in self.snapshot.access_points
        }
        hc_files = []
        hc_notes = []
        completed_bssids = tuple(dict.fromkeys(str(ap).upper() for ap, _sta in combos))
        converted = set()
        for (ap, _sta), verdict in combos.items():
            if ap in converted:
                continue
            converted.add(ap)
            ssid = ssid_by_bssid.get(str(ap).upper(), "")
            if not ssid or ssid == "__hidden__":
                hc_notes.append(f"{ap} 无信号名，跳过 22000。")
                continue
            if not bool((settings or {}).get("generate_22000", True)):
                hc_notes.append(f"{ssid}：22000 开关已关闭，未生成。")
                continue
            try:
                out = unique_result_path(
                    converted_output_dir(local_root), safe_result_stem(ssid, ap), ".22000"
                )
                write_22000(final_path, ssid, ap, out)
                hc_files.append((str(ap).upper(), ssid, str(out)))
            except Exception as exc:
                hc_notes.append(f"{ssid}：22000 未生成：{exc}")
        if combos:
            detail = f"发现 {len(combos)} 个可跑包组合（PMKID {pmkid_count} 个）。"
            verdict = "convertible"
        else:
            # P 的原始包一定保留，结论只描述内容，不复用 H 的“未保留文件”话术。
            detail = f"包中未发现可跑包组合（{analysis.status}），原始包已保留。"
            verdict = ("none" if result.filtered_bssids and analysis.status not in {"none", "partial", "unknown"}
                       else analysis.status)
        return replace(
            result,
            pcapng_path=final_path,
            verdict=verdict,
            verdict_detail=detail,
            convertible_count=len(combos),
            pmkid_count=pmkid_count,
            hc22000_files=tuple(hc_files),
            hc22000_note="".join(hc_notes),
            completed_bssids=completed_bssids,
        )

    def _pmkid_final_stem(self, band, session_id, filtered_bssids):
        """决定 PMKID 最终文件名词干：单目标用其信号名，否则用 band + 会话短 ID。"""

        ssid_by_bssid = {
            point.bssid.upper(): (point.ssid or "")
            for point in self.snapshot.access_points
        }
        names = {
            ssid_by_bssid.get(str(value).upper(), "")
            for value in (filtered_bssids or ())
        }
        if len(names) == 1:
            only = next(iter(names))
            if only:
                first = str((filtered_bssids or ("",))[0])
                return safe_result_stem(only, first)
        return f"pmkid-{band}-{str(session_id)[:8]}"

    def capture_handshake_passive(
        self,
        session_id,
        settings,
        target,
        cancel_event=None,
        progress_callback=None,
        message_callback=None,
    ):
        """对一个已扫描目标执行有限时长的被动 H 任务。

        返回 HandshakeCaptureResult。副作用：创建本任务 M 接口和目录、运行本任务 A 工具
        并同步原始 CAP；不执行 D 操作、不删除或修改任何 UCI 配置，任何退出路径都尝试
        精确清理。settings 中 allow_radio_takeover 为真且目标频段无空闲 radio 时，会先
        快照无线状态再临时关闭对应 radio（抓完自动恢复）；settings 中 active_deauth
        为真时，会按间隔对目标已发现客户端逐个发送定点去认证小包（需用户在设置页开启
        并在启动确认中授权）；两个确认都必须由页面层在主线程提前完成，本方法不创建弹窗。
        """

        if not self.ssh_client.connected:
            raise RuntimeError("OpenWrt 尚未连接，不能开始定向握手任务。")
        local_root = settings.get("resolved_output_dir")
        if not local_root:
            raise RuntimeError("结果目录无效，请重新选择 Windows 本地保存位置。")
        Path(local_root).mkdir(parents=True, exist_ok=True)
        workspace = CaptureWorkspaceFactory.create(session_id, local_session_root(), "/tmp/winbox-capture")
        self._running = True
        primary_error = None
        takeover_record = None
        try:
            phy = self._find_scan_radio(
                target.band, cancel_event, target.channel,
                bool(settings.get("idle_radio_only", False)), message_callback,
            )
            self.workspace_manager.create(workspace, cancel_event)
            takeover_record = self._maybe_takeover(
                workspace, session_id, phy, settings, cancel_event,
                target_channel=target.channel,
                message_callback=message_callback,
            )
            record = self.radio_session.create(
                session_id,
                phy,
                target.band,
                cancel_event=cancel_event,
                idle_radio_only=bool(settings.get("idle_radio_only", False)),
            )
            result = self.handshake_capture.capture_passive(
                workspace,
                record.interface,
                session_id,
                target,
                settings.get("idle_timeout_seconds", 180) or 180,
                self.workspace_manager,
                cancel_event,
                progress_callback,
                bool(settings.get("active_deauth", False)),
                "",
                lambda: self.radio_session.heal_link(cancel_event),
            )
            if result.verdict in ("none", "partial"):
                # 包里没有 EAPOL，或有 EAPOL 但凑不出可跑包组合，密码学上无价值，
                # 不落盘；会话临时目录在成功清理时一并消失。
                return replace(result, cap_path="")
            stem = safe_result_stem(target.ssid, target.bssid)
            final_path = finalize_result_file(
                result.cap_path,
                local_root,
                stem,
                ".cap",
            )
            hc_path, hc_note, hcx_path, hcx_note = _convert_handshake_products(
                final_path, target, local_root, stem, result.verdict, settings
            )
            # 原始包删除看“有没有转换产物剩下”，22000 与 HCCAPX 任一成功即可。
            kept_cap = _maybe_drop_raw_cap(
                final_path, result.verdict, hc_path or hcx_path, settings
            )
            return replace(
                result,
                cap_path=kept_cap,
                hc22000_path=hc_path,
                hc22000_note=hc_note,
                hccapx_path=hcx_path,
                hccapx_note=hcx_note,
            )
        except Exception as exc:
            primary_error = _ssh_lost_error(self.ssh_client, exc)
            raise _fail_with_site(primary_error, workspace) from exc
        finally:
            self._finish_capture_task(workspace, primary_error, takeover_record)

    def verify_passwords(
        self,
        session_id,
        settings,
        targets,
        cancel_event=None,
        progress_callback=None,
        message_callback=None,
        pause_control=None,
    ):
        """对多个已扫描目标逐个在线试密码，返回 (结局元组, 恢复异常说明)。

        高风险任务：临时 STA 会改动路由器 wireless/network/firewall，验证器先唯一
        备份、finally 手术恢复；本方法不做 radio 接管（STA 需在业务 radio 上关联），
        确认必须由页面层在主线程提前完成。字典为空直接抛错，已试部分保留计数。
        """

        targets = tuple(targets or ())
        if not targets:
            raise ValueError("在线密码验证至少需要一个已扫描目标。")
        if not self.ssh_client.connected:
            raise RuntimeError("OpenWrt 尚未连接，不能开始在线密码验证。")
        local_root = settings.get("resolved_output_dir")
        if not local_root:
            raise RuntimeError("结果目录无效，请重新选择 Windows 本地保存位置。")
        dictionary = str(settings.get("password_dictionary") or "").strip()
        if not dictionary or not Path(dictionary).is_file():
            raise RuntimeError("密码字典不存在，请先在抓包设置中选择字典文件。")
        Path(local_root).mkdir(parents=True, exist_ok=True)
        workspace = CaptureWorkspaceFactory.create(session_id, local_session_root(), "/tmp/winbox-capture")
        self._running = True
        primary_error = None
        restore_errors = ""
        reporter = PasswordVerificationReporter(targets, settings, message_callback, progress_callback)
        candidates = ()
        try:
            self.workspace_manager.create(workspace, cancel_event)
            candidates, skipped = OpenWrtPasswordVerifier.load_candidates(dictionary)
            if not candidates:
                raise RuntimeError("字典中没有可用候选（只要 8-64 字符的非空行）。")
            if message_callback is not None:
                skip_note = f"，跳过 {skipped} 行" if skipped else ""
                message_callback(
                    f"字典载入 {len(candidates)} 个候选{skip_note}，开始逐个试连。",
                    "info",
                )
            results = self.password_verifier.verify_targets(
                targets,
                candidates,
                session_id,
                Path(local_root),
                cancel_event,
                reporter.progress,
                reporter.target_event,
                pause_control=pause_control,
            )
            restore_errors = self.password_verifier.last_restore_errors
            if cancel_event is not None and cancel_event.is_set():
                raise PasswordVerifyCancelled("在线密码验证已取消。")
            if restore_errors:
                restore_errors = "路由器配置恢复未完成，请检查无线配置和网络状态后重新连接。"
        except Exception as exc:
            reporter.interrupted(isinstance(exc, PasswordVerifyCancelled))
            primary_error = _ssh_lost_error(self.ssh_client, exc)
            # 验证期间的异常可能回显含 key 的命令，禁止转发到 worker 消息/诊断。
            if candidates:
                if isinstance(exc, PasswordVerifyCancelled):
                    primary_error = RuntimeError("在线密码验证已取消。")
                    if self.password_verifier.last_restore_errors:
                        primary_error = RuntimeError(
                            "在线密码验证已取消；路由器配置恢复未完成，请重新连接并检查无线配置和网络状态。"
                        )
                elif primary_error is not exc:
                    primary_error = RuntimeError("OpenWrt SSH 连接已断开，请重新登录后检查配置恢复情况。")
                else:
                    primary_error = RuntimeError(
                        "在线密码验证执行或恢复出错，请检查路由器连接、无线配置和结果目录权限。"
                    )
            raise _fail_with_site(primary_error, workspace) from exc
        finally:
            # V 结尾的网络重启本来就可能闪断 SSH：主体成功时远端临时目录清不掉
            # 只记入恢复备注，不推翻“已找到密码”的成功结论；主体失败仍按原链路抛错。
            if pause_control is not None:
                pause_control.finish()
            try:
                self._finish_capture_task(workspace, primary_error)
            except RuntimeError as cleanup_exc:
                if primary_error is None:
                    restore_errors = "；".join(
                        filter(None, [restore_errors, "远端临时目录未清理，请重新连接并检查配置恢复情况。"])
                    )
                else:
                    raise RuntimeError(
                        f"{primary_error}；清理临时资源失败，请重新连接并检查配置恢复情况。"
                    ) from cleanup_exc
        return results, restore_errors

    def run_wps(
        self,
        session_id,
        settings,
        targets,
        mode,
        cancel_event=None,
        progress_callback=None,
        message_callback=None,
    ):
        """对多个已扫描目标逐个跑 Pin，返回结局元组。

        参数 mode 是 normal/second/offline/combo。每个目标独立建 monitor（占用则
        按确认走接管）、跑完精确恢复；单个目标失败记因继续下一个，只有取消或 SSH
        中断才整体中断（已完成部分保留）。确认必须由页面层在主线程提前完成。
        """

        targets = tuple(targets or ())
        if not targets:
            raise ValueError("WPS 任务至少需要一个已扫描目标。")
        if mode not in ("normal", "second", "offline", "combo"):
            raise ValueError(f"不支持的 Pin 模式：{mode}。")
        if not self.ssh_client.connected:
            raise RuntimeError("OpenWrt 尚未连接，不能开始 WPS 任务。")
        local_root = settings.get("resolved_output_dir")
        if not local_root:
            raise RuntimeError("结果目录无效，请重新选择 Windows 本地保存位置。")
        Path(local_root).mkdir(parents=True, exist_ok=True)
        workspace = CaptureWorkspaceFactory.create(session_id, local_session_root(), "/tmp/winbox-capture")
        self._running = True
        primary_error = None
        options = dict(settings.get("wps_defaults", {}) or {})
        results = []
        try:
            self.workspace_manager.create(workspace, cancel_event)
            for index, target in enumerate(targets):
                if cancel_event is not None and cancel_event.is_set():
                    raise _BatchInterrupted("任务已取消。")
                if not self.ssh_client.connected:
                    raise _BatchInterrupted(
                        "OpenWrt SSH 连接已断开，任务被迫中断。"
                    )
                label = _mask_name(settings, target.ssid, target.bssid)
                if message_callback is not None:
                    message_callback(
                        f"正在 Pin 第 {index + 1}/{len(targets)} 个：{label}。",
                        "info",
                    )
                takeover_record = None
                errors = []
                try:
                    phy = self._find_scan_radio(
                        target.band, cancel_event, idle_radio_only=bool(settings.get("idle_radio_only", False)),
                        message_callback=message_callback,
                    )
                    takeover_record = self._maybe_takeover(
                        workspace, session_id, phy, settings, cancel_event,
                        f"w{index}", task_type="wps",
                        message_callback=message_callback,
                    )
                    record = self.radio_session.create(
                        session_id, phy, target.band, cancel_event=cancel_event,
                        idle_radio_only=bool(settings.get("idle_radio_only", False)),
                    )
                except Exception as exc:
                    # 接管完成后 M 接口准备失败也必须恢复 radio，不能让后续手动
                    # 启停看到“配置已启用、运行接口未回来”的半恢复状态。
                    errors.extend(self._restore_task_wireless(workspace, takeover_record))
                    if cancel_event is not None and cancel_event.is_set():
                        detail = "；".join(errors)
                        if detail:
                            raise _BatchInterrupted(f"任务已取消；清理异常：{detail}") from exc
                        raise _BatchInterrupted("任务已取消。") from exc
                    if not self.ssh_client.connected:
                        detail = "；".join(errors)
                        suffix = f"；清理异常：{detail}" if detail else ""
                        raise _BatchInterrupted(
                            f"OpenWrt SSH 连接已断开，任务被迫中断（原错误：{exc}）。{suffix}"
                        ) from exc
                    results.append(WpsTargetResult(
                        bssid=str(target.bssid or ""), ssid=str(target.ssid or ""),
                        mode=mode,
                        note="；".join(
                            filter(None, [f"准备 monitor 失败：{exc}"] + errors)
                        ),
                    ))
                    continue
                try:
                    outcome = self.wps_capture.run_targets(
                        workspace,
                        record.interface,
                        session_id,
                        (target,),
                        mode,
                        options,
                        Path(local_root),
                        self.workspace_manager,
                        cancel_event,
                        progress_callback,
                    )[0]
                except Exception as exc:
                    if cancel_event is not None and cancel_event.is_set():
                        raise _BatchInterrupted("任务已取消。") from exc
                    if not self.ssh_client.connected:
                        raise _BatchInterrupted(
                            f"OpenWrt SSH 连接已断开，任务被迫中断（原错误：{exc}）。"
                        ) from exc
                    outcome = WpsTargetResult(
                        bssid=str(target.bssid or ""), ssid=str(target.ssid or ""),
                        mode=mode, note=str(exc),
                    )
                finally:
                    errors.extend(self._restore_task_wireless(workspace, takeover_record))
                if errors:
                    outcome = replace(
                        outcome,
                        note="；".join(filter(None, [outcome.note] + errors)),
                    )
                results.append(outcome)
            for outcome in results:
                _emit_wps_message(message_callback, outcome, mask_ssid=_mask_on(settings, "ssid"),
                      mask_bssid=_mask_on(settings, "bssid"))
            return tuple(results)
        except Exception as exc:
            primary_error = _ssh_lost_error(self.ssh_client, exc)
            raise _fail_with_site(primary_error, workspace) from exc
        finally:
            self._finish_capture_task(workspace, primary_error)

    def capture_handshakes_passive(
        self,
        session_id,
        settings,
        targets,
        cancel_event=None,
        progress_callback=None,
        message_callback=None,
        *,
        target_callback=None,
        stop_on_idle_unavailable=False,
    ):
        """对多个已扫描目标逐个执行定向任务，最多循环指定轮数。

        每轮跳过已出可跑包结论的目标；普通目标失败继续，取消/断连/恢复失败整体中断。
        自动调用方通过 stop_on_idle_unavailable 要求空闲拒绝停整轮；手动默认继续。
        target_callback 在目标落盘后、下一目标与最终清理前回传结构化结果。
        副作用与单目标一致，只是 M 接口按目标创建删除、接管按目标恢复、远端目录在
        最后统一清理；任一确认都必须由页面层在主线程提前完成，本方法不创建弹窗。
        message_callback(text, level) 是线程安全的过程播报，目标开始与结束时逐条通知。
        """

        unique = {}
        for target in targets or ():
            key = normalize_bssid(target.bssid)
            normalized = replace(target, bssid=key)
            if key in unique and unique[key] != normalized:
                raise ValueError("目标存在重复且冲突的记录，请重新扫描后确认。")
            unique[key] = normalized
        targets = tuple(unique.values())
        if not targets:
            raise ValueError("多目标定向任务至少需要一个已扫描目标。")
        if not self.ssh_client.connected:
            raise RuntimeError("OpenWrt 尚未连接，不能开始定向握手任务。")
        local_root = settings.get("resolved_output_dir")
        if not local_root:
            raise RuntimeError("结果目录无效，请重新选择 Windows 本地保存位置。")
        Path(local_root).mkdir(parents=True, exist_ok=True)
        workspace = CaptureWorkspaceFactory.create(session_id, local_session_root(), "/tmp/winbox-capture")
        self._running = True
        primary_error = None
        latest = {}
        retained = []
        cleanup_errors = []
        status = "completed"
        note = ""
        order = [target.bssid for target in targets]
        try:
            self.workspace_manager.create(workspace, cancel_event)
            pending = list(targets)
            total = len(pending)
            max_rounds = _resolve_max_rounds(settings)
            round_no = 0
            while True:
                round_no += 1
                if max_rounds is not None and round_no > max_rounds:
                    break
                if not pending:
                    break
                if message_callback is not None:
                    message_callback(
                        f"进入第 {round_no} 轮，还有 {len(pending)} 个目标未出可跑包结果。",
                        "info",
                    )
                current = list(pending)
                pending = []
                for index, target in enumerate(current):
                    if cancel_event is not None and cancel_event.is_set():
                        raise _BatchInterrupted("任务已取消。")
                    if not self.ssh_client.connected:
                        raise _BatchInterrupted("OpenWrt SSH 连接已断开，任务被迫中断。", "disconnected")
                    if message_callback is not None:
                        label = _mask_name(settings, target.ssid, target.bssid)
                        message_callback(
                            f"正在抓取第 {index + 1}/{total} 个：{label}（第 {round_no} 轮）",
                            "info",
                        )
                    entry, retry = self._capture_single_handshake(
                        workspace,
                        session_id,
                        settings,
                        local_root,
                        target,
                        index,
                        total,
                        round_no,
                        cancel_event,
                        progress_callback,
                        message_callback,
                    )
                    previous = latest.get(target.bssid)
                    if entry.result is not None and entry.result.verdict in _CONVERTIBLE_VERDICTS:
                        retry = False
                    elif entry.error or entry.error_code or entry.result is None:
                        retry = False
                    elif (previous is not None and previous.result is not None
                          and entry.result.content_fingerprint
                          and entry.result.content_fingerprint == previous.result.content_fingerprint):
                        entry = replace(entry, stop_reason="no_progress", result=replace(
                            entry.result, verdict_detail=entry.result.verdict_detail
                            + "连续两轮完整等待后的目标内容相同，无进展，已停止重复采集。"))
                        retry = False
                    elif entry.result.verdict == "unknown" and max_rounds is None:
                        entry = replace(entry, stop_reason="unknown", result=replace(
                            entry.result, verdict_detail=entry.result.verdict_detail
                            + "无法判断内容进展，已停止无限重复；请检查原始文件。"))
                        retry = False
                    if previous and previous.result and any((
                        previous.result.cap_path, previous.result.hc22000_path, previous.result.hccapx_path,
                    )):
                        retained.append(previous)
                    latest[target.bssid] = entry
                    if entry.error or entry.error_code:
                        primary_error = RuntimeError(entry.error or entry.error_code)
                    cleanup_errors.extend(entry.cleanup_errors)
                    if target_callback is not None:
                        target_callback(entry)
                    if entry.cleanup_errors:
                        raise _BatchInterrupted("目标清理失败，已停止后续目标。", "failed")
                    if stop_on_idle_unavailable and entry.error_code == "idle_radio_unavailable":
                        raise _BatchInterrupted(entry.error, "idle_radio_unavailable")
                    if cancel_event is not None and cancel_event.is_set():
                        raise _BatchInterrupted("任务已取消。")
                    _emit_target_message(message_callback, entry, mask_ssid=_mask_on(settings, "ssid"),
                         mask_bssid=_mask_on(settings, "bssid"))
                    if retry:
                        pending.append(target)
        except _BatchInterrupted as exc:
            status, note = exc.status, str(exc)
            cleanup_errors.extend(exc.cleanup_errors)
            primary_error = exc
        except Exception as exc:
            primary_error = _ssh_lost_error(self.ssh_client, exc)
            status = "cancelled" if cancel_event is not None and cancel_event.is_set() else "failed"
            note = str(_fail_with_site(primary_error, workspace))
        finally:
            try:
                if progress_callback is not None:
                    progress_callback(HandshakeCaptureUpdate(0, 0, stage="cleaning"))
            except Exception as exc:
                status = "failed"
                note = "；".join(filter(None, (note, f"发布清理进度失败：{exc}")))
            finally:
                try:
                    self._finish_capture_task(workspace, primary_error)
                except Exception as exc:
                    cleanup_errors.extend(getattr(exc, "cleanup_errors", (str(exc),)))
        cancelled = cancel_event is not None and cancel_event.is_set()
        if cancelled:
            status = "cancelled"
            note = "任务已取消。" + note if "已取消" not in note else note
        elif cleanup_errors and status == "completed":
            status = "failed"
        if primary_error is not None and not note:
            note = str(_fail_with_site(primary_error, workspace))
        return HandshakeBatchResult(
            cancelled or status == "cancelled", _ordered_results(latest, order), note,
            status, tuple(cleanup_errors), tuple(retained),
        )

    def _capture_single_handshake(
        self,
        workspace,
        session_id,
        settings,
        local_root,
        target,
        index,
        total,
        round_no,
        cancel_event,
        progress_callback,
        message_callback=None,
    ):
        """执行批次中的单个目标，返回 (HandshakeTargetResult, 是否值得再试)。

        取消与 SSH 中断直接抛出，由批量循环转为部分返回；其他异常记入该目标后
        继续下一个目标。恢复错误结构化返回，由外层停止批次；已落地产物仍保留。
        """

        label = _mask_name(settings, target.ssid, target.bssid)
        takeover_record = None
        try:
            phy = self._find_scan_radio(
                target.band, cancel_event, target.channel,
                bool(settings.get("idle_radio_only", False)), message_callback,
            )
            takeover_record = self._maybe_takeover(
                workspace,
                session_id,
                phy,
                settings,
                cancel_event,
                f"r{round_no}t{index}",
                target_channel=target.channel,
                message_callback=message_callback,
            )
            record = self.radio_session.create(
                session_id,
                phy,
                target.band,
                cancel_event=cancel_event,
                idle_radio_only=bool(settings.get("idle_radio_only", False)),
            )
        except Exception as exc:
            # 接管成功后，创建 M 接口仍可能因驱动、取消或连接中断失败。此前此分支
            # 直接返回，漏掉 radio 恢复，导致 UCI 显示“已启用”但运行接口未回来。
            # 准备阶段也必须按正常收尾顺序精确恢复本任务动过的对象。
            preparation_errors = self._restore_task_wireless(workspace, takeover_record)
            if cancel_event is not None and cancel_event.is_set():
                detail = "；".join(preparation_errors)
                if detail:
                    raise _BatchInterrupted(f"任务已取消；清理异常：{detail}", cleanup_errors=preparation_errors) from exc
                raise _BatchInterrupted("任务已取消。") from exc
            if not self.ssh_client.connected:
                detail = "；".join(preparation_errors)
                suffix = f"；清理异常：{detail}" if detail else ""
                raise _BatchInterrupted(
                    f"OpenWrt SSH 连接已断开，任务被迫中断（原错误：{exc}）。{suffix}",
                    "disconnected", preparation_errors,
                ) from exc
            return HandshakeTargetResult(
                target, None, "；".join([str(exc)] + preparation_errors),
                "idle_radio_unavailable" if isinstance(exc, IdleRadioUnavailable) else "preparation_failed",
                tuple(preparation_errors),
            ), False

        def labeled(progress):
            if progress_callback is None:
                return
            progress_callback(
                replace(
                    progress,
                    target_label=label,
                    target_index=index,
                    target_total=total,
                    round_no=round_no,
                )
            )

        errors = []
        try:
            result = self.handshake_capture.capture_passive(
                workspace,
                record.interface,
                session_id,
                target,
                settings.get("idle_timeout_seconds", 180) or 180,
                self.workspace_manager,
                cancel_event,
                labeled,
                bool(settings.get("active_deauth", False)),
                f"r{round_no}t{index}",
                lambda: self.radio_session.heal_link(cancel_event),
            )
        except Exception as exc:
            errors.extend(getattr(exc, "cleanup_errors", ()))
            errors.extend(self._restore_task_wireless(workspace, takeover_record))
            if cancel_event is not None and cancel_event.is_set():
                raise _BatchInterrupted("任务已取消。", cleanup_errors=errors) from exc
            if not self.ssh_client.connected:
                raise _BatchInterrupted(f"OpenWrt SSH 连接已断开，任务被迫中断（原错误：{exc}）。", "disconnected", errors) from exc
            return HandshakeTargetResult(
                target, None, str(exc),
                "idle_radio_unavailable" if isinstance(exc, IdleRadioUnavailable) else "capture_failed",
                tuple(errors),
            ), False
        errors.extend(self._restore_task_wireless(workspace, takeover_record))
        if result.verdict in ("none", "partial"):
            # 无 EAPOL 或凑不出可跑包组合都不落盘（无密码学价值），但都值得再试；
            # 调用方按 verdict 区分显示，partial 标“有反应、值得再试”。
            note = "；".join(errors)
            return (
                HandshakeTargetResult(target, replace(result, cap_path=""), note, cleanup_errors=tuple(errors)),
                True,
            )
        stem = safe_result_stem(target.ssid, target.bssid)
        labeled(HandshakeCaptureUpdate(0, 0, stage="saving"))
        try:
            final_path = finalize_result_file(
                result.cap_path, local_root, stem, ".cap"
            )
        except Exception as exc:
            return HandshakeTargetResult(target, None, str(exc), "save_failed", tuple(errors)), False
        hc_path, hc_note, hcx_path, hcx_note = _convert_handshake_products(
            final_path, target, local_root, stem, result.verdict, settings
        )
        final_result = replace(
            result,
            cap_path=_maybe_drop_raw_cap(
                final_path, result.verdict, hc_path or hcx_path, settings
            ),
            hc22000_path=hc_path,
            hc22000_note=hc_note,
            hccapx_path=hcx_path,
            hccapx_note=hcx_note,
        )
        error_text = "；".join(errors)
        retry = result.verdict not in _CONVERTIBLE_VERDICTS
        return HandshakeTargetResult(target, final_result, error_text, cleanup_errors=tuple(errors)), retry

    def _maybe_takeover(self, workspace, session_id, phy, settings, cancel_event, tag="", task_type="handshake", target_channel=0, message_callback=None):
        """用户已在主线程确认且 phy 被占用时快照并接管，否则返回 None。

        确认必须由页面层提前完成，本方法不创建弹窗；空闲或定向目标同信道直接返回 None，
        不做任何事。tag 用于区分同一会话内多个目标的快照文件名，task_type 写入
        接管记录供恢复流程识别任务类型。target_channel 仅用于定向 H；批次授权
        不代表每个目标都需接管，执行前重新核对实际选中 phy 的信道。"""

        if bool(settings.get("idle_radio_only", False)):
            # 创建接口前由 RadioSession 再次核实；任何接管授权均不能覆盖严格模式。
            return None
        authorized = bool(settings.get("allow_radio_takeover"))
        if not authorized and not target_channel:
            return None
        phy_interfaces, channels, diag = read_iwdev_complete(
            self.command_runner, "check_phy_free", cancel_event
        )
        if not phy_interfaces.get(phy) and (
            phy in phy_interfaces or phy in set(diag["expected"] or ())
        ):
            return None
        if target_channel and channels.get(phy) == target_channel:
            if message_callback is not None:
                message_callback(f"选卡复核：{phy} 与目标同信道 {target_channel}，复用且无需接管。", "info")
            return None
        if not authorized:
            raise RuntimeError(
                "当前无线状态已变化，目标信道需要接管无线网卡，但本次尚未授权。"
                "请重新连接更新设备信息，再确认接管后重试。"
            )
        if message_callback is not None:
            reason = f"目标信道 {target_channel} 与业务信道不同" if target_channel else "任务需要独立使用射频/跳频"
            message_callback(f"选卡复核：{phy} 存在业务接口，{reason}，按本次确认临时接管，结束后恢复。", "warning")
        return self._takeover_phy_for_session(workspace, session_id, phy, cancel_event, tag, task_type)

    def _takeover_phy_for_session(self, workspace, session_id, phy, cancel_event, tag="", task_type="handshake"):
        """为本次任务快照并接管被占用的 phy，返回恢复凭据。

        参数 tag 区分同一会话内多个目标，避免快照与记录文件名互相覆盖；为空时
        沿用旧文件名。副作用：抓取无线快照并写入本次本地目录（wireless-snapshot
        与 takeover-journal，前缀按 tag 区分，供失败排查与下次连接恢复）；随后临
        时关闭对应 radio。任一步失败都直接抛异常，不进入抓包。
        """

        snapshot_text = self.radio_takeover.snapshot_wireless(cancel_event)
        radio = self.radio_takeover.resolve_radio(phy, snapshot_text, cancel_event)
        safe_tag = "".join(char for char in str(tag) if char.isalnum())[:8]
        snapshot_name = f"wireless-snapshot-{safe_tag}.txt" if safe_tag else "wireless-snapshot.txt"
        journal_name = f"takeover-journal-{safe_tag}.json" if safe_tag else "takeover-journal.json"
        try:
            workspace.local_dir.mkdir(parents=True, exist_ok=True)
            # 快照含路由器无线明文密码，落盘前脱敏；内存原文仅用于本次映射，不再外传。
            redacted = re.sub(r"\.key='[^']*'", ".key='***'", snapshot_text)
            (workspace.local_dir / snapshot_name).write_text(
                redacted, encoding="utf-8", errors="replace"
            )
        except OSError as exc:
            raise RuntimeError(f"无线快照本地落盘失败，拒绝接管无线网卡：{exc}") from exc
        record = self.radio_takeover.takeover_phy(phy, radio, session_id, cancel_event)
        journal = SessionJournal(
            session_id=str(session_id),
            task_type=str(task_type or CaptureTaskType.HANDSHAKE.value),
            remote_work_dir=str(workspace.remote_dir),
            monitor_section="",
            backup_path=snapshot_name,
            cleanup_stage=f"takeover:{radio}",
            radio=radio,
            interfaces=tuple(record.interfaces),
        )
        try:
            (workspace.local_dir / journal_name).write_text(
                json.dumps(journal.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except (OSError, TypeError, ValueError) as exc:
            raise RuntimeError(f"接管记录本地落盘失败，拒绝继续抓包：{exc}") from exc
        self._notify_signal_changed(cancel_event)
        return record

    def _restore_task_wireless(self, workspace, takeover_record):
        """恢复本任务 monitor 与接管 radio，返回清理错误列表，不抛异常。

        供单目标收尾与多目标逐个收尾共用；调用方决定错误如何合并上报。
        """

        errors = []
        try:
            self.radio_session.restore(cancel_event=None)
        except Exception as exc:
            errors.append(f"临时无线接口：{exc}")
        if takeover_record is not None:
            try:
                self.radio_takeover.restore(takeover_record, cancel_event=None)
            except Exception as exc:
                diag_name = collect_tool_failure_diagnostics(
                    self.command_runner,
                    workspace,
                    self.workspace_manager,
                    "restore",
                    cancel_event=None,
                )
                note = "；无线诊断已一并保留。" if diag_name else ""
                errors.append(f"无线恢复：{exc}{note}")
            else:
                try:
                    audit_note = self.radio_takeover.audit_restore(
                        takeover_record, cancel_event=None
                    )
                except Exception:
                    audit_note = ""
                if audit_note:
                    try:
                        (workspace.local_dir / "takeover-restore-audit.txt").write_text(
                            audit_note + "\n", encoding="utf-8", errors="replace"
                        )
                    except OSError:
                        pass
                    errors.append(audit_note)
        self._notify_signal_changed(cancel_event=None)
        return errors

    def _finish_capture_task(self, workspace, primary_error=None, takeover_record=None):
        """收尾本任务资源，并在失败时同时保留主错误和清理错误。

        参数：workspace 是本次唯一目录；primary_error 是任务主体异常或 None；
        takeover_record 是本次接管的恢复凭据或 None。返回值：无。副作用：先删除本
        任务 M 接口，再恢复被接管的 radio，最后清理远端目录；清理失败会抛出包含资源
        名称的异常，M 接口删除失败时保留 radio_session.record，供后续恢复流程重试。
        """

        cleanup_errors = self._restore_task_wireless(workspace, takeover_record)
        try:
            if not self.workspace_manager.cleanup_remote(workspace, cancel_event=None):
                cleanup_errors.append("远端工作目录：设备拒绝删除或命令执行失败")
        except Exception as exc:
            cleanup_errors.append(f"远端工作目录：{exc}")
        from modules.capture_services.local_cache_cleanup import acknowledge_session
        safe_local_cleanup = not cleanup_errors and not self.process_manager.handles()
        try:
            acknowledge_session(workspace, safe_local_cleanup)
        except (OSError, ValueError) as exc:
            cleanup_errors.append(f"本地安全凭据：{exc}")
        if primary_error is None and not cleanup_errors and safe_local_cleanup:
            # 成功时清理本机会话临时目录；失败时保留现场，位置已附在错误信息中。
            # 最终产物此前已搬运到输出根目录，不受影响。
            from modules.platform_services.owned_cache import inventory, delete_inventory
            if workspace.local_dir.exists():
                try:
                    delete_inventory(workspace.local_dir.parent,
                                     inventory(workspace.local_dir.parent, workspace.local_dir))
                except (OSError, ValueError) as exc:
                    cleanup_errors.append(f"本地工作目录：{exc}")
        self._running = False
        if not cleanup_errors:
            return
        cleanup_detail = "；".join(cleanup_errors)
        if primary_error is not None:
            raise CaptureCleanupError(
                f"{primary_error}；清理临时资源时又发生错误：{cleanup_detail}。"
                "建议保持设备在线并重新连接，让 WinBox 重试恢复。",
                tuple(getattr(primary_error, "cleanup_errors", ())) + tuple(cleanup_errors),
            ) from primary_error
        raise CaptureCleanupError(
            f"任务主体已结束，但清理临时资源失败：{cleanup_detail}。"
            "建议保持设备在线并重新连接，让 WinBox 重试恢复。", cleanup_errors,
        )

    def _find_scan_radio(self, band, cancel_event, target_channel=0, idle_radio_only=False, message_callback=None):
        """选择用于抓包的 phy：优先空闲，其次定向目标同信道，最后按频段回退。

        返回值：单个 phy（如 phy0）。空闲 radio（无任何无线接口）可自由切换抓包信道而不
        影响路由器自身业务；只有全部 radio 都被占用时才回退到按目标频段的业务信道选择，
        此时长时守信道可能与业务冲突，由 radio_session 在实际切信道时给出诊断。`iw dev`
        读取自带 sysfs 完整性校验，缺 phy 会自动重读。
        """

        try:
            phy_interfaces, phy_channels, diag = read_iwdev_complete(
                self.command_runner, "find_scan_radio", cancel_event
            )
        except Exception as exc:
            if not idle_radio_only or (cancel_event is not None and cancel_event.is_set()):
                raise
            raise IdleRadioUnavailable(
                "仅使用空闲网卡已开启，但无法读取无线硬件/接口清单，已拒绝使用。"
                "请检查设备连接并刷新无线信息后再试。"
            ) from exc

        def chosen(phy, reason):
            if message_callback is not None:
                message_callback(f"选用无线网卡 {phy}（{band}）：{reason}。", "info")
            return phy

        if idle_radio_only:
            notes = []
            for phy in sorted(set(phy_interfaces) | set(diag["expected"])):
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("选择空闲无线网卡已取消。")
                if phy_interfaces.get(phy):
                    notes.append(f"{phy} 存在无线接口（含未连接 STA，均算占用）")
                    continue
                try:
                    require_idle_phy(self.command_runner, phy, cancel_event)
                except IdleRadioUnavailable as exc:
                    notes.append(str(exc))
                    continue
                if self._phy_supports_band(phy, band, cancel_event):
                    return chosen(phy, "已核实整块射频空闲，不复用业务接口、不接管；创建前再次核实")
                notes.append(f"{phy} 不支持 {band}")
            detail = "；".join(notes) or "没有可核实的无线硬件信息"
            raise IdleRadioUnavailable(
                f"仅使用空闲网卡已开启，{band} 没有可用的空闲射频：{detail}。"
                "本次不接管、不停用原业务；请更换有空闲射频的频段/设备。"
            )
        if not phy_interfaces:
            raise RuntimeError(
                "无法识别 OpenWrt 无线接口结构，不能安全创建 monitor 接口。"
                f"本次 `iw dev` 输出摘要：{diag['excerpt'] or '<空>'}。"
            )
        seen_parts = []
        for phy, ifaces in sorted(phy_interfaces.items()):
            if not ifaces:
                seen_parts.append(f"{phy}=空闲")
            else:
                seen_parts.append(
                    f"{phy}={','.join(ifaces)}(信道{phy_channels.get(phy, '未知')})"
                )
        for phy in sorted(set(diag["expected"]) - set(phy_interfaces)):
            seen_parts.append(f"{phy}=空闲(无网卡实例)")
        seen = "; ".join(seen_parts)
        # 硬件在但 dump 缺失的 phy 同样视为空闲（两种独立读取都无网卡实例）；
        # 连硬件未知的不在此列，保持保守。
        free_phys = sorted(
            {phy for phy, ifaces in phy_interfaces.items() if not ifaces}
            | {phy for phy in diag["expected"] if phy not in phy_interfaces}
        )
        if free_phys:
            # 优先选择支持目标频段的空闲 radio；无法判断频段支持时按支持处理，让实际切信道
            # 步骤验证，避免因猜错能力而拒绝本可用的电台。
            band_free = [
                phy for phy in free_phys if self._phy_supports_band(phy, band, cancel_event)
            ]
            if band_free:
                return chosen(band_free[0], "无无线接口，优先使用空闲射频，无需接管")
        # 没有支持该频段的空闲 radio：回退到承载该频段业务的 radio。若它正被业务占用，
        # 长时守信道可能与业务冲突，由 radio_session 在实际切信道时给出诊断。
        candidates = sorted(
            phy
            for phy, ifaces in phy_interfaces.items()
            if ifaces and _channel_matches_band(phy_channels.get(phy), band)
        )
        # 与页面的同信道免接管判断一致，不能仅按 phy 名称选中另一块跨信道电台。
        if target_channel:
            same_channel = [phy for phy in candidates if phy_channels.get(phy) == target_channel]
            if same_channel:
                return chosen(same_channel[0], f"存在业务接口，但与目标同信道 {target_channel}，无需接管")
        if candidates:
            return chosen(candidates[0], "存在业务接口，按业务频段回退；保留原任务的复用/接管授权规则")
        # `iw dev` 在无线重载或 STA 未关联时可能只缺信道，接口和 phy 本身仍完整。
        # 此时不能把未知误判为“不承载目标频段”：以 `iw phy info` 实测能力补一次，
        # 后续接管仍会快照、关闭、恢复该 radio，不会猜 UCI 映射或改错频段。
        unknown_channel_candidates = sorted(
            phy
            for phy, ifaces in phy_interfaces.items()
            if ifaces
            and not _channel_matches_band(phy_channels.get(phy), "2.4G")
            and not _channel_matches_band(phy_channels.get(phy), "5G")
            and self._phy_supports_band(phy, band, cancel_event)
        )
        if unknown_channel_candidates:
            return chosen(unknown_channel_candidates[0], "存在业务接口且信道未知，按频段能力回退；不视为空闲")
        # 最后兜底：phy 上如果全是未连接的 STA（如用户已停用本频段业务，仅剩断开的
        # 上行 STA），同样没有实际业务可扰；频段能力用 iw phy 实测确认，不猜。
        idle_sta = self._find_idle_sta_phy(band, phy_interfaces, cancel_event)
        if idle_sta is not None:
            return chosen(idle_sta, "仅检测到未连接 STA，按原手动策略回退；不视为严格空闲射频")
        name = "2.4G" if band == "2.4G" else "5G"
        if free_phys:
            raise RuntimeError(
                f"{name} 频段没有可用的空闲无线网卡，且承载 {name} 业务的网卡已全部被占用。"
                f"当前无线状态：{seen}。{diag['note']}"
                "请更换抓包频段，或先停用路由器上对应的无线业务后再试。"
            )
        raise RuntimeError(
            f"未找到承载 {name} 业务的无线接口，且没有空闲无线网卡可接管。"
            f"当前无线状态：{seen}。{diag['note']}"
            "若该频段没有空闲 radio，请更换抓包频段，或先停用路由器上对应的无线业务后再试。"
        )

    def _phy_supports_band(self, phy, band, cancel_event):
        """只读探测单个 phy 的频段能力，无法判断时返回 True 让切信道步骤验证。"""

        result = self.command_runner.run(
            "probe_phy_band",
            f"iw phy {quote_argument(phy)} info 2>/dev/null",
            timeout=10,
            cancel_event=cancel_event,
        )
        if result.exit_code != 0:
            return True
        low = (2400, 2500) if band == "2.4G" else (5000, 6000)
        for line in result.stdout.splitlines():
            # freqs 行形如 "* 2412 MHz [1] (30.0 dBm)"，取第一个 MHz 频率判断频段。
            freq = _parse_phy_frequency(line)
            if freq is None:
                continue
            if low[0] <= freq <= low[1]:
                return True
        return False

    def _find_idle_sta_phy(self, band, phy_interfaces, cancel_event):
        """找全是未连接 STA 的 phy，返回首个频段能力匹配的，否则返回 None。

        参数 band 是目标频段。逐个 phy 检查：接口必须全部是 managed(STA) 类型且
        `iw dev <iface> link` 明确未连接，有一个已连接或类型不明就跳过；频段用
        iw phy 实测，不猜。类型读不到时整条兜底放弃，保守报 402。
        """

        try:
            iface_types = read_iface_types(self.command_runner, cancel_event)
        except Exception:
            return None
        if not iface_types:
            return None
        for phy in sorted(phy_interfaces):
            ifaces = phy_interfaces.get(phy) or ()
            if not ifaces:
                continue
            if any(iface_types.get(iface, "") != "managed" for iface in ifaces):
                continue
            try:
                idle = all(
                    sta_link_down(self.command_runner, iface, cancel_event)
                    for iface in ifaces
                )
            except Exception:
                continue
            if not idle:
                continue
            try:
                if self._phy_supports_band(phy, band, cancel_event):
                    return phy
            except Exception:
                continue
        return None

    def is_running(self):
        """返回是否存在本后端启动的远程抓包任务。"""

        return self._running

    def stop(self):
        """幂等停止入口；后续实现必须按本次记录的远程 PID 清理。"""

        self._running = False
        self.ssh_client.close()
