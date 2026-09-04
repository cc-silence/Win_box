"""OpenWrt monitor 接口事务边界。"""

from dataclasses import dataclass

from modules.capture_services.openwrt.command_builder import normalize_channel, quote_argument


@dataclass(frozen=True)
class RadioSessionRecord:
    """只记录本会话创建或修改的无线对象，用于精确恢复。"""

    session_id: str
    radio: str
    interface: str
    uci_section: str
    original_state_path: str = ""


class OpenWrtRadioSession:
    """负责创建和恢复本任务 monitor，不删除默认 AP 或其他 monitor。"""

    def __init__(self, command_runner):
        self.command_runner = command_runner
        self.record = None

    @property
    def active(self):
        """返回是否已记录本次 monitor 会话。"""

        return self.record is not None

    def clear_record(self):
        """确认远端恢复完成后清除内存记录，不执行命令。"""

        self.record = None

    def create(self, session_id, phy_name, band, channel=0, cancel_event=None):
        """创建本任务专属 monitor 接口。

        参数：phy_name 是探测到的 phy；band 用于记录；channel 为 0 时交给扫描工具跳频。
        返回 RadioSessionRecord。副作用：使用 `iw` 添加临时接口并启用；不修改 UCI，
        不执行 wifi reload，不删除现有 AP/STA 或其他 monitor。
        """

        if self.record is not None:
            raise RuntimeError("当前已有 OpenWrt monitor 会话。")
        safe_session = "".join(char for char in str(session_id) if char.isalnum())[:8]
        if not safe_session:
            raise ValueError("抓包会话 ID 不合法。")
        phy = str(phy_name or "").strip()
        if not phy.startswith("phy") or not phy[3:].isdigit():
            raise ValueError(f"无线 phy 名称不合法：{phy or '<空>'}")
        interface = f"wbmon{safe_session}"[:15]
        add_result = self.command_runner.run(
            "create_monitor",
            f"iw phy {quote_argument(phy)} interface add {quote_argument(interface)} type monitor",
            timeout=15,
            cancel_event=cancel_event,
        )
        if add_result.exit_code != 0:
            detail = (add_result.stderr or add_result.stdout).strip()
            raise RuntimeError(f"创建 OpenWrt monitor 接口失败：{detail or add_result.exit_code}")
        # 接口一旦创建就先登记所有权。后续启用或设置信道失败时，即使即时回滚也失败，
        # 恢复流程仍知道只能处理这个由本任务创建的接口。
        self.record = RadioSessionRecord(
            str(session_id),
            phy,
            interface,
            "",
        )
        try:
            link_result = self.command_runner.run(
                "activate_monitor",
                f"ip link set dev {quote_argument(interface)} up",
                timeout=10,
                cancel_event=cancel_event,
            )
            if link_result.exit_code != 0:
                raise RuntimeError(
                    "启用 monitor 接口失败："
                    + ((link_result.stderr or link_result.stdout).strip() or str(link_result.exit_code))
                )
            if int(channel or 0):
                normalized_channel = normalize_channel(channel)
                channel_result = self.command_runner.run(
                    "set_monitor_channel",
                    f"iw dev {quote_argument(interface)} set channel {normalized_channel}",
                    timeout=10,
                    cancel_event=cancel_event,
                )
                if channel_result.exit_code != 0:
                    raise RuntimeError(
                        "设置 monitor 信道失败："
                        + ((channel_result.stderr or channel_result.stdout).strip() or str(channel_result.exit_code))
                    )
            return self.record
        except Exception as primary_error:
            try:
                self.restore(cancel_event=None)
            except Exception as cleanup_error:
                raise RuntimeError(
                    f"{primary_error}；回滚临时无线接口又失败：{cleanup_error}。"
                    "已保留恢复记录，请保持设备在线后重试清理。"
                ) from primary_error
            raise

    def restore(self, cancel_event=None):
        """只删除本会话创建的 monitor 接口；确认删除后才清除恢复记录。

        删除失败且接口仍存在时保留 record，调用方可以重试或写入恢复日志。接口已经由
        其他清理路径删除时视为成功，不会误操作任何其他接口。
        """

        record = self.record
        if record is None:
            return True
        result = self.command_runner.run(
            "remove_monitor",
            f"iw dev {quote_argument(record.interface)} del",
            timeout=10,
            cancel_event=cancel_event,
        )
        if result.exit_code != 0:
            # 接口已不存在也视为恢复完成。
            check = self.command_runner.run(
                "check_monitor_removed",
                f"ip link show dev {quote_argument(record.interface)} >/dev/null 2>&1",
                timeout=5,
                cancel_event=cancel_event,
            )
            if check.exit_code == 0:
                raise RuntimeError(
                    "删除 monitor 接口失败："
                    + ((result.stderr or result.stdout).strip() or str(result.exit_code))
                )
        self.record = None
        return True
