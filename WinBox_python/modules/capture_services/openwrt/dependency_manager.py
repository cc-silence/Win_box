"""OpenWrt 抓包依赖检查和安装边界。"""

from modules.capture_services.openwrt.models import DependencyInfo, DependencyState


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
