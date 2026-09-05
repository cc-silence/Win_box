"""OpenWrt 远程抓包后端骨架。"""

import ipaddress
import json
import re
import shutil
from dataclasses import replace
from pathlib import Path

from modules.capture_services.backends.base import CaptureBackend, CaptureBackendError
from modules.capture_services.openwrt.command_builder import quote_argument
from modules.capture_services.openwrt.command_runner import OpenWrtCommandRunner
from modules.capture_services.openwrt.dependency_manager import OpenWrtDependencyManager
from modules.capture_services.openwrt.device_probe import OpenWrtDeviceProbe
from modules.capture_services.openwrt.device_probe import read_iwdev_complete
from modules.capture_services.openwrt.handshake_capture import OpenWrtHandshakeCapture
from modules.capture_services.openwrt.models import (
    CaptureTaskType,
    OpenWrtConnectionResult,
    OpenWrtSessionSnapshot,
)
from modules.capture_services.openwrt.session_journal import SessionJournal
from modules.capture_services.openwrt.offline_package_repository import OfflinePackageRepository
from modules.capture_services.openwrt.password_verification import OpenWrtPasswordVerifier
from modules.capture_services.openwrt.pmkid_capture import OpenWrtPmkidCapture
from modules.capture_services.openwrt.radio_session import OpenWrtRadioSession
from modules.capture_services.openwrt.radio_takeover import OpenWrtRadioTakeover
from modules.capture_services.openwrt.result_converter import finalize_result_file, safe_result_stem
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


def _fail_with_site(exc, workspace):
    """把本地会话现场目录附到失败信息中；该目录失败时保留、成功时清理。"""

    try:
        site = str(workspace.local_dir)
    except Exception:
        return exc
    text = str(exc)
    if site and site not in text:
        return RuntimeError(f"{text}；本次现场保留在：{site}。")
    return exc


def _ssh_lost_error(ssh_client, exc):
    """SSH 已断开时把级联报错翻译成明确结论，附带原始错误；连接正常则原样返回。"""

    try:
        connected = ssh_client.connected
    except Exception:
        connected = True
    if connected:
        return exc
    return RuntimeError(f"OpenWrt SSH 连接已断开，任务被迫中断（原错误：{exc}）。")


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
            detail = "OpenWrt SSH 登录和设备探测完成。"
            if reaped > 0:
                detail += f"另清理了{reaped}个残留临时接口。"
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

    def disconnect(self):
        """关闭 SFTP/SSH并返回初始页面快照，不修改路由器配置。"""

        self.ssh_client.close()
        self._running = False
        self.snapshot = OpenWrtSessionSnapshot.initial()
        return self.snapshot

    def scan_wifi(self, session_id, settings, cancel_event=None, progress_callback=None):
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
            radio = self._find_scan_radio(band, cancel_event)
            self.workspace_manager.create(workspace, cancel_event)
            record = self.radio_session.create(session_id, radio, band, cancel_event=cancel_event)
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
    ):
        """执行被动 PMKID 原始包采集，并保证清理本任务临时资源。

        参数：手动过滤模式由 selected_bssids 指定目标；全局模式传空集合。返回
        PmkidCaptureResult。副作用：创建专属 monitor、运行本任务 hcxdumptool PID、同步
        原始 PCAPNG；不启用 active beacon，不发送 deauth，不修改 UCI。settings 中
        allow_radio_takeover 为真且目标频段无空闲 radio 时同样先快照再接管（跳频需要
        信道自由），确认必须由页面层在主线程提前完成。
        """

        if not self.ssh_client.connected:
            raise RuntimeError("OpenWrt 尚未连接，不能开始 PMKID 任务。")
        band = "5G" if settings.get("band") == "5G" else "2.4G"
        local_root = settings.get("resolved_output_dir")
        if not local_root:
            raise RuntimeError("结果目录无效，请重新选择 Windows 本地保存位置。")
        Path(local_root).mkdir(parents=True, exist_ok=True)
        workspace = CaptureWorkspaceFactory.create(session_id, local_session_root(), "/tmp/winbox-capture")
        self._running = True
        primary_error = None
        takeover_record = None
        try:
            phy = self._find_scan_radio(band, cancel_event)
            self.workspace_manager.create(workspace, cancel_event)
            takeover_record = self._maybe_takeover(
                workspace, session_id, phy, settings, cancel_event
            )
            record = self.radio_session.create(session_id, phy, band, cancel_event=cancel_event)
            result = self.pmkid_capture.capture(
                workspace,
                record.interface,
                session_id,
                settings.get("idle_timeout_seconds", 180) or 180,
                selected_bssids,
                self.workspace_manager,
                cancel_event,
                progress_callback,
            )
            final_path = finalize_result_file(
                result.pcapng_path,
                local_root,
                self._pmkid_final_stem(band, session_id, result.filtered_bssids),
                ".pcapng",
            )
            return replace(result, pcapng_path=str(final_path))
        except Exception as exc:
            primary_error = _ssh_lost_error(self.ssh_client, exc)
            raise _fail_with_site(primary_error, workspace) from exc
        finally:
            self._finish_capture_task(workspace, primary_error, takeover_record)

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
            phy = self._find_scan_radio(target.band, cancel_event)
            self.workspace_manager.create(workspace, cancel_event)
            takeover_record = self._maybe_takeover(
                workspace, session_id, phy, settings, cancel_event
            )
            record = self.radio_session.create(
                session_id,
                phy,
                target.band,
                cancel_event=cancel_event,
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
            )
            final_path = finalize_result_file(
                result.cap_path,
                local_root,
                safe_result_stem(target.ssid, target.bssid),
                ".cap",
            )
            return replace(result, cap_path=str(final_path))
        except Exception as exc:
            primary_error = _ssh_lost_error(self.ssh_client, exc)
            raise _fail_with_site(primary_error, workspace) from exc
        finally:
            self._finish_capture_task(workspace, primary_error, takeover_record)

    def _maybe_takeover(self, workspace, session_id, phy, settings, cancel_event):
        """用户已在主线程确认且 phy 被占用时快照并接管，否则返回 None。

        确认必须由页面层提前完成，本方法不创建弹窗；空闲 phy 直接返回 None，
        不做任何事。"""

        if not bool(settings.get("allow_radio_takeover")):
            return None
        if self._phy_is_free(phy, cancel_event):
            return None
        return self._takeover_phy_for_session(workspace, session_id, phy, cancel_event)

    def _phy_is_free(self, phy, cancel_event):
        """判断指定 phy 上是否没有任何无线接口；无法判断时按被占用处理。

        硬件在但两种独立读取都看不到网卡实例时视为 truly 空闲；连硬件未知才保守
        按占用处理。"""

        phy_interfaces, _channels, diag = read_iwdev_complete(
            self.command_runner, "check_phy_free", cancel_event
        )
        if phy in phy_interfaces:
            return not phy_interfaces[phy]
        return phy in set(diag["expected"] or ())

    def _takeover_phy_for_session(self, workspace, session_id, phy, cancel_event):
        """为本次任务快照并接管被占用的 phy，返回恢复凭据。

        副作用：抓取无线快照并写入本次本地目录（wireless-snapshot.txt 与
        takeover-journal.json，供失败排查与下次连接恢复）；随后临时关闭对应
        radio。任一步失败都直接抛异常，不进入抓包。
        """

        snapshot_text = self.radio_takeover.snapshot_wireless(cancel_event)
        radio = self.radio_takeover.resolve_radio(phy, snapshot_text, cancel_event)
        try:
            workspace.local_dir.mkdir(parents=True, exist_ok=True)
            # 快照含路由器无线明文密码，落盘前脱敏；内存原文仅用于本次映射，不再外传。
            redacted = re.sub(r"\.key='[^']*'", ".key='***'", snapshot_text)
            (workspace.local_dir / "wireless-snapshot.txt").write_text(
                redacted, encoding="utf-8", errors="replace"
            )
        except OSError as exc:
            raise RuntimeError(f"无线快照本地落盘失败，拒绝接管无线网卡：{exc}") from exc
        record = self.radio_takeover.takeover_phy(phy, radio, session_id, cancel_event)
        journal = SessionJournal(
            session_id=str(session_id),
            task_type=CaptureTaskType.HANDSHAKE.value,
            remote_work_dir=str(workspace.remote_dir),
            monitor_section="",
            backup_path="wireless-snapshot.txt",
            cleanup_stage=f"takeover:{radio}",
            radio=radio,
            interfaces=tuple(record.interfaces),
        )
        try:
            (workspace.local_dir / "takeover-journal.json").write_text(
                json.dumps(journal.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except (OSError, TypeError, ValueError) as exc:
            raise RuntimeError(f"接管记录本地落盘失败，拒绝继续抓包：{exc}") from exc
        return record

    def _finish_capture_task(self, workspace, primary_error=None, takeover_record=None):
        """收尾本任务资源，并在失败时同时保留主错误和清理错误。

        参数：workspace 是本次唯一目录；primary_error 是任务主体异常或 None；
        takeover_record 是本次接管的恢复凭据或 None。返回值：无。副作用：先删除本
        任务 M 接口，再恢复被接管的 radio，最后清理远端目录；清理失败会抛出包含资源
        名称的异常，M 接口删除失败时保留 radio_session.record，供后续恢复流程重试。
        """

        cleanup_errors = []
        try:
            self.radio_session.restore(cancel_event=None)
        except Exception as exc:
            cleanup_errors.append(f"临时无线接口：{exc}")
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
                cleanup_errors.append(f"无线恢复：{exc}{note}")
        try:
            if not self.workspace_manager.cleanup_remote(workspace, cancel_event=None):
                cleanup_errors.append("远端工作目录：设备拒绝删除或命令执行失败")
        except Exception as exc:
            cleanup_errors.append(f"远端工作目录：{exc}")
        if primary_error is None:
            # 成功时清理本机会话临时目录；失败时保留现场，位置已附在错误信息中。
            # 最终产物此前已搬运到输出根目录，不受影响。
            shutil.rmtree(workspace.local_dir, ignore_errors=True)
        self._running = False
        if not cleanup_errors:
            return
        cleanup_detail = "；".join(cleanup_errors)
        if primary_error is not None:
            raise RuntimeError(
                f"{primary_error}；清理临时资源时又发生错误：{cleanup_detail}。"
                "建议保持设备在线并重新连接，让 WinBox 重试恢复。"
            ) from primary_error
        raise RuntimeError(
            f"任务主体已结束，但清理临时资源失败：{cleanup_detail}。"
            "建议保持设备在线并重新连接，让 WinBox 重试恢复。"
        )

    def _find_scan_radio(self, band, cancel_event):
        """选择用于抓包的 phy：优先空闲 radio，其次按业务信道所在频段保守回退。

        返回值：单个 phy（如 phy0）。空闲 radio（无任何无线接口）可自由切换抓包信道而不
        影响路由器自身业务；只有全部 radio 都被占用时才回退到按目标频段的业务信道选择，
        此时长时守信道可能与业务冲突，由 radio_session 在实际切信道时给出诊断。`iw dev`
        读取自带 sysfs 完整性校验，缺 phy 会自动重读。
        """

        phy_interfaces, phy_channels, diag = read_iwdev_complete(
            self.command_runner, "find_scan_radio", cancel_event
        )
        if not phy_interfaces:
            raise RuntimeError(
                "无法识别 OpenWrt 无线接口结构，不能安全创建 monitor 接口。"
                f"本次 `iw dev` 输出摘要：{excerpt or '<空>'}。"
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
                return band_free[0]
        # 没有支持该频段的空闲 radio：回退到承载该频段业务的 radio。若它正被业务占用，
        # 长时守信道可能与业务冲突，由 radio_session 在实际切信道时给出诊断。
        candidates = sorted(
            phy
            for phy, ifaces in phy_interfaces.items()
            if ifaces and _channel_matches_band(phy_channels.get(phy), band)
        )
        if candidates:
            return candidates[0]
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

    def is_running(self):
        """返回是否存在本后端启动的远程抓包任务。"""

        return self._running

    def stop(self):
        """幂等停止入口；后续实现必须按本次记录的远程 PID 清理。"""

        self._running = False
        self.ssh_client.close()
