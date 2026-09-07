"""OpenWrt 抓包依赖检查和安装边界。"""

import base64
import hashlib
from pathlib import Path

from modules.capture_services.openwrt.command_builder import quote_argument
from modules.capture_services.openwrt.models import DependencyInfo, DependencyState
from modules.capture_services.openwrt.signal_commands import signal_probe_command
from modules.capture_services.openwrt.signal_manager import SignalError
from modules.capture_services.openwrt.signal_package_feed import (
    default_cache_dir,
    download_profile_packages,
    normalize_profile,
    parse_installed,
)

# 抓包依赖离线包固定目录；写死不接受参数。
DEPENDENCY_PACKAGE_DIR = "/tmp/winbox-dependency-pkgs"
# 在线安装空间底线：抓包包体积大，按固定值预检。
ONLINE_MIN_OVERLAY_KB = 32 * 1024


class OpenWrtDependencyManager:
    """集中管理 opkg 依赖，不修改软件源协议、不在检测阶段安装软件。"""

    FEATURE_PACKAGES = {
        "scan": ("aircrack-ng",),
        "handshake": ("aircrack-ng",),
        "pmkid": ("hcxdumptool", "aircrack-ng"),
        "wps": ("reaver", "aircrack-ng"),
    }
    FEATURE_COMMANDS = {
        "scan": ("airodump-ng",),
        "handshake": ("airodump-ng", "aireplay-ng"),
        "pmkid": ("hcxdumptool",),
        "wps": ("reaver",),
        # 在线密码验证使用 OpenWrt 固件基础命令，不对应额外第三方根包。
        "password": ("uci", "wifi", "ip"),
    }

    def __init__(self, command_runner):
        self.command_runner = command_runner

    def required_packages(self, enabled_features):
        """返回启用功能需要的去重包名；纯计算，无系统副作用。"""

        packages = []
        for feature in enabled_features:
            for package in self.FEATURE_PACKAGES.get(feature, ()):
                if package not in packages:
                    packages.append(package)
        return tuple(packages)

    def check(self, enabled_features, sftp_available, cancel_event=None):
        """通过只读 `command -v` 检查启用功能的真实命令。

        返回值：DependencyInfo 元组。副作用：只执行远端只读查询，不运行 opkg update/install。
        """

        results = []
        for feature, display_name in (
            ("scan", "信号扫描"),
            ("handshake", "常规抓包"),
            ("pmkid", "PMKID"),
            ("wps", "秒 Pin"),
            ("password", "猜密码"),
        ):
            if not bool(enabled_features.get(feature, False)):
                results.append(DependencyInfo(feature, display_name, DependencyState.DISABLED))
                continue
            commands = self.FEATURE_COMMANDS.get(feature, ())
            missing_commands = []
            for command in commands:
                result = self.command_runner.run(
                    f"dependency_{command}",
                    f"command -v {command} >/dev/null 2>&1",
                    timeout=10,
                    cancel_event=cancel_event,
                )
                if result.cancelled:
                    raise RuntimeError("OpenWrt 依赖检测已取消。")
                if result.timed_out:
                    raise RuntimeError(f"检测 OpenWrt 命令 {command} 超时。")
                if result.exit_code != 0:
                    missing_commands.append(command)
            packages = self.FEATURE_PACKAGES.get(feature, ()) if missing_commands else ()
            results.append(
                DependencyInfo(
                    feature,
                    display_name,
                    DependencyState.MISSING if missing_commands else DependencyState.READY,
                    tuple(packages),
                    "缺少命令：" + "、".join(missing_commands) if missing_commands else "命令可用",
                )
            )
        results.append(
            DependencyInfo(
                "sftp",
                "SFTP 同步",
                DependencyState.READY if sftp_available else DependencyState.MISSING,
                () if sftp_available else ("openssh-sftp-server",),
                "SFTP 可用" if sftp_available else "SSH 可登录，但 SFTP 子系统不可用",
            )
        )
        results.append(
            DependencyInfo(
                "converter",
                "结果转换",
                DependencyState.UNKNOWN,
                detail="将在确认 OpenWrt/Windows 转换器后检测",
            )
        )
        return tuple(results)

    def install_all(self, enabled_features, sftp_available, device, cache_dir,
                    cancel_event, message=None, uploader=None):
        """确认后安装缺失的抓包依赖，装完复测返回最新清单。

        message 为播报回调 (text, level)；缺项为零直接返回复测结果。
        在线（opkg）优先，联网类失败自动转本机下载离线安装。
        uploader 只用于单测注入，生产走 SSH 文件传输。
        """
        tell = message or (lambda _text, _level: None)
        tell("正在检查缺失依赖…", "info")
        wanted = self._missing_packages(
            self.check(enabled_features, sftp_available, cancel_event))
        if not wanted:
            tell("依赖齐全，无需安装。", "success")
            return self.check(enabled_features, sftp_available, cancel_event)
        tell("本次安装：" + "、".join(wanted) + "。", "info")
        try:
            self._install_online(wanted, cancel_event, tell)
        except SignalError as exc:
            if exc.code != "offline_retry":
                raise
            tell("路由器无法联网，改用本机下载安装（需要这台电脑联网）。", "warning")
            self._install_offline(
                wanted, device, cache_dir, sftp_available, cancel_event, tell,
                uploader)
        tell("正在复测依赖…", "info")
        return self.check(enabled_features, sftp_available, cancel_event)

    @staticmethod
    def _missing_packages(checked):
        """从检测结果收集缺失包名；保持功能顺序，去重。"""
        wanted = []
        for item in checked:
            if item.state.value == "missing" and item.missing_packages:
                for package in item.missing_packages:
                    if package not in wanted:
                        wanted.append(str(package))
        return wanted

    def _install_online(self, packages, cancel_event, tell):
        """opkg 更新源后逐包安装；联网失败转 offline_retry，其他失败诚实报错。"""
        self._preflight(ONLINE_MIN_OVERLAY_KB, cancel_event)
        try:
            self._execute_stage(
                "dependency_update", "opkg update", 180, cancel_event, "更新软件源")
        except SignalError as exc:
            if exc.code == "transport" and _looks_like_network(str(exc)):
                raise SignalError("offline_retry", str(exc)) from None
            raise
        total = len(packages)
        for position, package in enumerate(packages, start=1):
            tell(f"正在下载安装 {package}（第 {position}/{total} 个）…", "info")
            try:
                self._execute_stage(
                    "dependency_install_" + package,
                    "opkg install " + quote_argument(package),
                    600, cancel_event, f"安装 {package}")
            except SignalError as exc:
                if exc.code == "transport" and _looks_like_network(str(exc)):
                    raise SignalError("offline_retry", str(exc)) from None
                raise
            tell(f"{package} 安装完成。", "success")

    def _install_offline(self, wanted, device, cache_dir, sftp_available,
                         cancel_event, tell, uploader=None):
        """本机按档案下载闭包→传包→本地逐包安装；SFTP 缺失先用命令通道开路。

        核验由上层复测 `check()` 完成，这里只保证传装动作诚实报错。
        uploader 只用于单测注入，生产走 SSH 文件传输。
        """
        try:
            profile = normalize_profile(
                getattr(device, "version", ""),
                getattr(device, "package_architecture", ""),
                getattr(device, "package_manager", ""))
        except ValueError as exc:
            raise SignalError("environment", str(exc)) from None
        installed_text = self._execute_stage(
            "dependency_list_installed", "opkg list-installed",
            30, cancel_event, "读取已装软件包")
        try:
            paths = download_profile_packages(
                profile, parse_installed(installed_text),
                cache_dir or default_cache_dir(), cancel_event=cancel_event,
                wanted=tuple(wanted))
        except ValueError as exc:
            raise SignalError("environment", str(exc)) from None
        except RuntimeError as exc:
            raise SignalError("transport", f"本机下载安装包失败：{exc}") from None
        if not paths:
            return
        total_kb = sum(path.stat().st_size for path in paths) // 1024
        self._preflight(max(ONLINE_MIN_OVERLAY_KB, total_kb * 2), cancel_event)
        sftp_ok = bool(sftp_available) and self._sftp_usable()
        if not sftp_ok:
            tell("文件传输通道不可用，改用命令通道传输安装包（较慢）。", "warning")
        self._execute_stage(
            "dependency_mkdir", "mkdir -p " + DEPENDENCY_PACKAGE_DIR,
            30, cancel_event, "准备传包目录")
        try:
            total = len(paths)
            if uploader is not None:
                for position, path in enumerate(paths, start=1):
                    if cancel_event is not None and cancel_event.is_set():
                        raise SignalError("cancelled", "依赖安装已取消。")
                    tell(f"正在传输 {path.name}（第 {position}/{total} 个）…", "info")
                    uploader(str(path), DEPENDENCY_PACKAGE_DIR + "/" + path.name)
            else:
                for position, path in enumerate(paths, start=1):
                    if cancel_event is not None and cancel_event.is_set():
                        raise SignalError("cancelled", "依赖安装已取消。")
                    tell(f"正在传输 {path.name}（第 {position}/{total} 个）…", "info")
                    if sftp_ok:
                        try:
                            self._sftp_upload(str(path), DEPENDENCY_PACKAGE_DIR + "/" + path.name)
                        except SignalError:
                            tell("文件传输中断，改用命令通道继续。", "warning")
                            sftp_ok = False
                            self._exec_push(str(path), DEPENDENCY_PACKAGE_DIR + "/" + path.name,
                                            cancel_event)
                    else:
                        self._exec_push(str(path), DEPENDENCY_PACKAGE_DIR + "/" + path.name,
                                        cancel_event)
            for position, path in enumerate(paths, start=1):
                tell(f"正在安装 {path.name}（第 {position}/{total} 个）…", "info")
                self._execute_stage(
                    "dependency_offline_install",
                    "opkg install " + quote_argument(DEPENDENCY_PACKAGE_DIR + "/" + path.name),
                    300, cancel_event, f"安装 {path.name}")
                tell(f"{path.name} 安装完成。", "success")
        finally:
            try:
                self._execute(
                    "dependency_cleanup",
                    "rm -rf " + quote_argument(DEPENDENCY_PACKAGE_DIR),
                    30, cancel_event)
            except SignalError:
                pass

    def _preflight(self, min_overlay_kb, cancel_event):
        """复用信号探针做 opkg/root/空间预检；不满足直接拦截。"""
        import json
        try:
            data = json.loads(self._execute(
                "dependency_preflight", signal_probe_command(), 20, cancel_event))
            result = data["result"]
            opkg = result["opkg"] == 1
            root = result["root"] == 1
            overlay_kb = result.get("overlay_kb", -1)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise SignalError("internal", "路由器环境探针响应异常；请检查连接后重试。") from None
        if not opkg:
            raise SignalError(
                "environment",
                "该固件没有 opkg 包管理器，无法自动安装；请换用带 opkg 的固件或手动处理。")
        if not root:
            raise SignalError(
                "environment",
                "当前远程连接用户不是 root，无权安装软件包；请用 root 连接后重试。")
        if isinstance(overlay_kb, int) and 0 <= overlay_kb < min_overlay_kb:
            raise SignalError(
                "environment",
                f"路由器剩余空间不足（需要至少 {min_overlay_kb // 1024}MB）；请清理空间后重试。")

    def _sftp_usable(self):
        """执行器 SSH 客户端是否存在；真连通性在首次上传时验证。"""
        return getattr(getattr(self, "command_runner", None), "ssh_client", None) is not None

    def _sftp_upload(self, local_path, remote_path):
        """经执行器 SSH 客户端上传单个文件；失败抛 transport 由上层转命令通道。"""
        ssh_client = getattr(self.command_runner, "ssh_client", None)
        if ssh_client is None:
            raise SignalError("transport", "远程连接不可用，无法传输安装包。")
        try:
            sftp = ssh_client.open_sftp(timeout=60)
        except Exception:
            raise SignalError("transport", "文件传输通道打开失败。") from None
        try:
            sftp.put(local_path, remote_path)
        except Exception:
            raise SignalError("transport", "安装包传输中断。") from None
        finally:
            try:
                sftp.close()
            except Exception:
                pass

    def _exec_push(self, local_path, remote_path, cancel_event):
        """无 SFTP 时用命令通道分片传文件；验 sha256，不对版直接失败。"""
        digest = hashlib.sha256(Path(local_path).read_bytes()).hexdigest()
        chunks = base64.b64encode(Path(local_path).read_bytes()).decode("ascii")
        remote_tmp = remote_path + ".b64"
        self._execute(
            "dependency_push_init",
            "rm -f " + quote_argument(remote_tmp) + " " + quote_argument(remote_path),
            30, cancel_event)
        step = 48 * 1024
        for offset in range(0, len(chunks), step):
            if cancel_event is not None and cancel_event.is_set():
                raise SignalError("cancelled", "依赖安装已取消。")
            self._execute(
                "dependency_push_part",
                "printf '%s' " + quote_argument(chunks[offset:offset + step])
                + " >> " + quote_argument(remote_tmp),
                30, cancel_event)
        self._execute(
            "dependency_push_join",
            "base64 -d " + quote_argument(remote_tmp)
            + " > " + quote_argument(remote_path)
            + " && rm -f " + quote_argument(remote_tmp),
            60, cancel_event)
        out = self._execute(
            "dependency_push_verify",
            "sha256sum " + quote_argument(remote_path),
            30, cancel_event)
        if not str(out or "").startswith(digest):
            raise SignalError("transport", "安装包传输校验失败；请检查连接后重试。")

    @staticmethod
    def _stage_reason(stderr):
        """按 opkg 常见错误关键字给具体原因；只做子串匹配，不回传原始输出。"""
        text = (stderr or "")[-2048:].lower()
        if "could not lock" in text:
            return "opkg 正被其他任务占用，稍后重试"
        if "no space left on device" in text:
            return "路由器空间不足"
        if "unknown package" in text:
            return "软件源中没有该软件包，固件源可能过旧"
        if any(key in text for key in (
                "bad address", "couldn't resolve", "failed to download",
                "wget returned", "connection timed out", "network is unreachable")):
            return "路由器联网或 DNS 异常"
        if "permission denied" in text:
            return "当前用户权限不足"
        return "请检查联网、空间与 opkg 状态"

    def _execute(self, command_name, command, timeout, cancel_event):
        """执行单条命令返回 stdout；取消/超时/非零退出转脱敏错误。"""
        if cancel_event is not None and cancel_event.is_set():
            raise SignalError("cancelled", "依赖安装已取消。")
        try:
            result = self.command_runner.run(
                command_name, command, timeout=timeout, cancel_event=cancel_event)
        except Exception:
            raise SignalError("transport", "路由器远程连接异常；请重新登录后刷新核对。") from None
        if result.cancelled:
            raise SignalError("cancelled", "依赖安装已取消。")
        if result.timed_out:
            raise SignalError("transport", "路由器命令超时；请检查路由器负载后重试。")
        if result.exit_code != 0:
            raise SignalError("transport", "路由器命令执行失败；请检查连接和权限后重试。")
        return result.stdout

    def _execute_stage(self, command_name, command, timeout, cancel_event, stage):
        """分阶段执行安装命令；取消/超时/失败各自给明确说法。"""
        if cancel_event is not None and cancel_event.is_set():
            raise SignalError("cancelled", "依赖安装已取消。")
        try:
            result = self.command_runner.run(
                command_name, command, timeout=timeout, cancel_event=cancel_event)
        except Exception:
            raise SignalError("transport", "路由器远程连接异常；请重新登录后刷新核对。") from None
        if result.cancelled:
            raise SignalError("cancelled", "依赖安装已取消。")
        if result.timed_out:
            raise SignalError(
                "transport", f"{stage}超时；请检查路由器负载与网速后重试。")
        if result.exit_code != 0:
            raise SignalError(
                "transport", f"{stage}失败：{self._stage_reason(result.stderr)}；请处理后重试。")
        return result.stdout


def _looks_like_network(message):
    """判断在线安装失败是否像没网：更新源阶段失败或明确联网原因。"""
    return "更新软件源" in message or "联网或 DNS" in message
