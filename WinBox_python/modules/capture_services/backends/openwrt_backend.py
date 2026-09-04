"""OpenWrt 远程抓包后端骨架。"""

import ipaddress
import re
from dataclasses import replace

from modules.capture_services.backends.base import CaptureBackend, CaptureBackendError
from modules.capture_services.openwrt.command_runner import OpenWrtCommandRunner
from modules.capture_services.openwrt.dependency_manager import OpenWrtDependencyManager
from modules.capture_services.openwrt.device_probe import OpenWrtDeviceProbe
from modules.capture_services.openwrt.handshake_capture import OpenWrtHandshakeCapture
from modules.capture_services.openwrt.models import OpenWrtConnectionResult, OpenWrtSessionSnapshot
from modules.capture_services.openwrt.offline_package_repository import OfflinePackageRepository
from modules.capture_services.openwrt.password_verification import OpenWrtPasswordVerifier
from modules.capture_services.openwrt.pmkid_capture import OpenWrtPmkidCapture
from modules.capture_services.openwrt.radio_session import OpenWrtRadioSession
from modules.capture_services.openwrt.remote_process import RemoteProcessManager
from modules.capture_services.openwrt.result_converter import CaptureResultConverter
from modules.capture_services.openwrt.ssh_client import OpenWrtSshClient
from modules.capture_services.openwrt.ssh_client import HostKeyConfirmationRequired
from modules.capture_services.openwrt.wifi_scanner import OpenWrtWifiScanner
from modules.capture_services.openwrt.wps_capture import OpenWrtWpsCapture
from modules.capture_services.openwrt.workspace import CaptureWorkspaceFactory, CaptureWorkspaceManager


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
            return OpenWrtConnectionResult(
                status="connected",
                detail="OpenWrt SSH 登录和设备探测完成。",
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
        local_root = settings.get("resolved_output_dir")
        if not local_root:
            raise RuntimeError("抓包结果目录无效，请重新选择 Windows 本地保存位置。")
        workspace = CaptureWorkspaceFactory.create(session_id, local_root, "/tmp/winbox-capture")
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
            primary_error = exc
            raise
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
        原始 PCAPNG；不启用 active beacon，不发送 deauth，不修改 UCI。
        """

        if not self.ssh_client.connected:
            raise RuntimeError("OpenWrt 尚未连接，不能开始 PMKID 任务。")
        band = "5G" if settings.get("band") == "5G" else "2.4G"
        local_root = settings.get("resolved_output_dir")
        if not local_root:
            raise RuntimeError("结果目录无效，请重新选择 Windows 本地保存位置。")
        workspace = CaptureWorkspaceFactory.create(session_id, local_root, "/tmp/winbox-capture")
        self._running = True
        primary_error = None
        try:
            phy = self._find_scan_radio(band, cancel_event)
            self.workspace_manager.create(workspace, cancel_event)
            record = self.radio_session.create(session_id, phy, band, cancel_event=cancel_event)
            return self.pmkid_capture.capture(
                workspace,
                record.interface,
                session_id,
                settings.get("idle_timeout_seconds", 180) or 180,
                selected_bssids,
                self.workspace_manager,
                cancel_event,
                progress_callback,
            )
        except Exception as exc:
            primary_error = exc
            raise
        finally:
            self._finish_capture_task(workspace, primary_error)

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
        并同步原始 CAP；不执行 D 操作、不修改 UCI，任何退出路径都尝试精确清理。
        """

        if not self.ssh_client.connected:
            raise RuntimeError("OpenWrt 尚未连接，不能开始定向握手任务。")
        local_root = settings.get("resolved_output_dir")
        if not local_root:
            raise RuntimeError("结果目录无效，请重新选择 Windows 本地保存位置。")
        workspace = CaptureWorkspaceFactory.create(session_id, local_root, "/tmp/winbox-capture")
        self._running = True
        primary_error = None
        try:
            phy = self._find_scan_radio(target.band, cancel_event)
            self.workspace_manager.create(workspace, cancel_event)
            record = self.radio_session.create(
                session_id,
                phy,
                target.band,
                channel=target.channel,
                cancel_event=cancel_event,
            )
            return self.handshake_capture.capture_passive(
                workspace,
                record.interface,
                session_id,
                target,
                settings.get("idle_timeout_seconds", 180) or 180,
                self.workspace_manager,
                cancel_event,
                progress_callback,
            )
        except Exception as exc:
            primary_error = exc
            raise
        finally:
            self._finish_capture_task(workspace, primary_error)

    def _finish_capture_task(self, workspace, primary_error=None):
        """收尾本任务资源，并在失败时同时保留主错误和清理错误。

        参数：workspace 是本次唯一目录；primary_error 是任务主体异常或 None。返回值：无。
        副作用：尝试删除本任务 M 接口和远端目录；清理失败会抛出包含资源名称的异常，M
        接口删除失败时保留 radio_session.record，供后续恢复流程重试。
        """

        cleanup_errors = []
        try:
            self.radio_session.restore(cancel_event=None)
        except Exception as exc:
            cleanup_errors.append(f"临时无线接口：{exc}")
        try:
            if not self.workspace_manager.cleanup_remote(workspace, cancel_event=None):
                cleanup_errors.append("远端工作目录：设备拒绝删除或命令执行失败")
        except Exception as exc:
            cleanup_errors.append(f"远端工作目录：{exc}")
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
        """从 `iw dev` 和 `iwinfo` 选择唯一对应频段的 phy，歧义时拒绝猜测。"""

        result = self.command_runner.run(
            "find_scan_radio",
            "iw dev 2>/dev/null",
            timeout=12,
            cancel_event=cancel_event,
        )
        if result.exit_code != 0:
            raise RuntimeError("无法读取 OpenWrt 无线接口，不能安全创建 monitor 接口。")
        interface_channels = {}
        current_phy = ""
        current_interface = ""
        for line in result.stdout.splitlines():
            match = re.match(r"\s*phy#(\d+)", line)
            if match:
                current_phy = "phy" + match.group(1)
                current_interface = ""
                continue
            match = re.match(r"\s*Interface\s+(\S+)", line)
            if match and current_phy:
                current_interface = match.group(1)
                continue
            match = re.match(r"\s*channel\s+(\d+)\s+\(", line)
            if match and current_phy and current_interface:
                interface_channels[current_interface] = (current_phy, int(match.group(1)))
        candidates = {
            phy
            for phy, channel in interface_channels.values()
            if (band == "2.4G" and channel <= 14) or (band == "5G" and channel > 14)
        }
        if len(candidates) != 1:
            name = "2.4G" if band == "2.4G" else "5G"
            raise RuntimeError(f"未能唯一确定 {name} 对应的无线 phy；请先确认该频段已有正常接口。")
        return candidates.pop()

    def is_running(self):
        """返回是否存在本后端启动的远程抓包任务。"""

        return self._running

    def stop(self):
        """幂等停止入口；后续实现必须按本次记录的远程 PID 清理。"""

        self._running = False
        self.ssh_client.close()
