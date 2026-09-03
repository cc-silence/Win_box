"""OpenWrt 系统和无线能力探测。"""

import re

from modules.capture_services.openwrt.models import OpenWrtDeviceInfo, OpenWrtRadioInfo


class OpenWrtDeviceProbe:
    """通过只读命令生成 OpenWrtDeviceInfo，不修改无线或网络配置。

    参数：command_runner 是已连接的 OpenWrtCommandRunner。返回值是不可变设备模型。
    副作用：会在远端执行只读 shell 命令；每条命令有超时并支持取消。
    """

    def __init__(self, command_runner):
        self.command_runner = command_runner

    def probe(self, cancel_event=None):
        """读取版本、架构、内存、存储、radio 和 SFTP 能力。"""

        system = self._run(
            "system_info",
            "cat /etc/openwrt_release 2>/dev/null; "
            "printf '\\n__WINBOX_UNAME__='; uname -m; "
            "printf '__WINBOX_KERNEL__='; uname -r; "
            "printf '__WINBOX_HOSTNAME__='; hostname 2>/dev/null; printf '\\n'; "
            "cat /proc/meminfo 2>/dev/null; "
            "printf '__WINBOX_PACKAGE_MANAGER__='; "
            "if command -v opkg >/dev/null 2>&1; then printf opkg; "
            "elif command -v apk >/dev/null 2>&1; then printf apk; else printf unknown; fi; printf '\\n'",
            cancel_event,
        )
        if system.exit_code != 0 or system.cancelled or system.timed_out:
            raise RuntimeError(self._result_error(system, "读取 OpenWrt 系统信息失败"))
        wireless = self._run(
            "wireless_info",
            "command -v uci >/dev/null 2>&1 && "
            "command -v iwinfo >/dev/null 2>&1 && "
            "uci show wireless 2>/dev/null && "
            "iwinfo 2>/dev/null && "
            "ip -o link 2>/dev/null",
            cancel_event,
        )
        storage = self._run("storage_info", "df -k / 2>/dev/null", cancel_event)
        if wireless.cancelled or storage.cancelled:
            raise RuntimeError("OpenWrt 设备探测已取消。")
        if wireless.timed_out or storage.timed_out:
            raise RuntimeError("读取 OpenWrt 无线或存储信息超时，请检查 SSH 连接和设备负载。")
        # 精简固件可能没有 iwinfo/ip -o；这不应把有效 SSH 登录误报为认证失败。
        # 无线字段保留未知，后续依赖/能力状态会明确禁用相应抓包按钮。
        if storage.exit_code != 0:
            raise RuntimeError(self._result_error(storage, "读取 OpenWrt 存储信息失败"))
        device = self._parse(system.stdout, wireless.stdout, storage.stdout)
        if (
            not device.version
            or not device.target
            or not device.package_architecture
            or device.package_manager not in {"opkg", "apk"}
        ):
            raise RuntimeError(
                "目标 SSH 主机不是可识别的 OpenWrt，或固件缺少 release/target/架构信息。"
            )
        return device

    def _run(self, name, command, cancel_event):
        """统一使用 15 秒只读探测命令，避免设备无响应时无限等待。"""

        return self.command_runner.run(name, command, timeout=15, cancel_event=cancel_event)

    @staticmethod
    def _result_error(result, prefix):
        """把命令结果转换为不含密码的诊断文本。"""

        detail = (result.stderr or result.stdout).strip()
        return f"{prefix}；退出码：{result.exit_code}；{detail}" if detail else f"{prefix}；退出码：{result.exit_code}"

    @staticmethod
    def _parse(system_text, wireless_text, storage_text):
        """解析常见 OpenWrt/BusyBox 输出，解析失败的字段保留未知。"""

        def value(pattern, text):
            match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
            return match.group(1).strip().strip("'\"") if match else ""

        version = value(r"DISTRIB_RELEASE=['\"]?([^'\"\r\n]+)", system_text)
        revision = value(r"DISTRIB_REVISION=['\"]?([^'\"\r\n]+)", system_text)
        target = value(r"DISTRIB_TARGET=['\"]?([^'\"\r\n]+)", system_text)
        package_arch = value(r"DISTRIB_ARCH=['\"]?([^'\"\r\n]+)", system_text)
        hostname = value(r"__WINBOX_HOSTNAME__=([^\r\n]+)", system_text)
        architecture = value(r"__WINBOX_UNAME__=([^\r\n]+)", system_text)
        kernel_version = value(r"__WINBOX_KERNEL__=([^\r\n]+)", system_text)
        package_manager = value(r"__WINBOX_PACKAGE_MANAGER__=([^\r\n]+)", system_text)
        mem_match = re.search(r"MemTotal:\s+(\d+)\s+kB", system_text, re.IGNORECASE)
        memory_mb = int(mem_match.group(1)) // 1024 if mem_match else None
        free_match = re.search(r"MemAvailable:\s+(\d+)\s+kB", system_text, re.IGNORECASE)
        free_memory_mb = int(free_match.group(1)) // 1024 if free_match else None
        storage_match = re.search(
            r"^\S+\s+\d+\s+\d+\s+(\d+)\s+\d+%\s+/\s*$",
            storage_text,
            re.MULTILINE,
        )
        free_storage_mb = int(storage_match.group(1)) // 1024 if storage_match else None
        # SFTP 是否可用必须以 Paramiko 实际打开子系统的结果为准，不能猜安装路径。
        sftp_available = None
        radio_names = sorted(set(re.findall(r"\b(radio\d+)\b", wireless_text, re.IGNORECASE)))
        radios = []
        for name in radio_names:
            band = value(
                rf"wireless\.{re.escape(name)}\.band=['\"]?([^'\"\r\n]+)",
                wireless_text,
            )
            hwmode = value(
                rf"wireless\.{re.escape(name)}\.hwmode=['\"]?([^'\"\r\n]+)",
                wireless_text,
            )
            normalized_bands = []
            band_text = (band or hwmode).casefold()
            if any(marker in band_text for marker in ("2g", "11g", "2.4")):
                normalized_bands.append("2.4G")
            if any(marker in band_text for marker in ("5g", "11a", "5.")):
                normalized_bands.append("5G")
            radios.append(
                OpenWrtRadioInfo(
                    name=name,
                    bands=tuple(normalized_bands),
                    monitor_supported=None,
                )
            )
        return OpenWrtDeviceInfo(
            hostname=hostname,
            version=version,
            revision=revision,
            target=target,
            architecture=architecture,
            package_architecture=package_arch,
            package_manager=package_manager,
            kernel_version=kernel_version,
            memory_mb=memory_mb,
            free_memory_mb=free_memory_mb,
            free_storage_mb=free_storage_mb,
            sftp_available=sftp_available,
            radios=tuple(radios),
        )
