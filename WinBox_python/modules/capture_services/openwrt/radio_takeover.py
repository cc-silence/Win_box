"""OpenWrt 无线接管事务：快照、临时关闭、恢复校验。

只在目标频段没有空闲 radio、且用户已在主线程确认的前提下使用。实现原则：
只用 `wifi down/up` 切换接口状态，不删除、不修改任何 UCI 配置；破坏性步骤之前
必须先拿到无线快照；恢复失败必须给出可手动执行的恢复命令。
"""

import time
from dataclasses import dataclass, field
from typing import Tuple

from modules.capture_services.openwrt.command_builder import quote_argument
from modules.capture_services.openwrt.device_probe import read_iwdev_complete


@dataclass(frozen=True)
class RadioTakeoverRecord:
    """一次无线接管的恢复凭据，只描述本任务动过的 radio。"""

    session_id: str
    radio: str
    phy: str
    interfaces: Tuple[str, ...] = field(default_factory=tuple)


class OpenWrtRadioTakeover:
    """负责被占用 radio 的安全接管与恢复，不负责页面弹窗。

    参数：command_runner 是已连接的 OpenWrtCommandRunner。所有远端操作都有超时和
    取消；任何歧义（phy 与 radio 无法唯一对应、快照为空）都直接拒绝，不猜测。
    """

    def __init__(self, command_runner):
        self.command_runner = command_runner

    def snapshot_wireless(self, cancel_event=None):
        """只读抓取无线配置与接口快照，返回原始文本。

        副作用：执行 `uci show wireless`、`iw dev`、`wifi status`；失败或快照为空时
        抛出 RuntimeError，调用方不得继续破坏性步骤。
        """

        result = self.command_runner.run(
            "snapshot_wireless",
            "uci show wireless 2>/dev/null; "
            "printf '\\n__WINBOX_SNAP_IWDEV__\\n'; iw dev 2>/dev/null; "
            "printf '\\n__WINBOX_SNAP_WIFISTATUS__\\n'; wifi status 2>/dev/null",
            timeout=20,
            cancel_event=cancel_event,
        )
        if result.exit_code != 0 or result.cancelled or result.timed_out:
            raise RuntimeError("无线快照抓取失败，拒绝接管无线网卡。")
        text = result.stdout or ""
        head = text.split("__WINBOX_SNAP_IWDEV__")[0]
        if "wireless.radio" not in head:
            raise RuntimeError("无线快照中没有无线配置，拒绝接管无线网卡。")
        return text

    def resolve_radio(self, phy, snapshot_text, cancel_event=None):
        """把 phy（如 phy0）唯一映射到 UCI radio（如 radio0）。

        参数：phy 是 `iw dev` 中的编号；snapshot_text 是 snapshot_wireless 的结果。
        返回值：radio 名。映射方式是比较内核设备路径与 UCI `path` 的末段；无法唯一
        对应时抛出 RuntimeError，调用方不得继续。
        """

        phy_name = str(phy or "").strip()
        if not phy_name.startswith("phy") or not phy_name[3:].isdigit():
            raise ValueError(f"无线 phy 名称不合法：{phy_name or '<空>'}")
        result = self.command_runner.run(
            "resolve_radio_device",
            f"readlink -f /sys/class/ieee80211/{quote_argument(phy_name)}/device 2>/dev/null",
            timeout=10,
            cancel_event=cancel_event,
        )
        device_base = (result.stdout or "").strip().rstrip("/").split("/")[-1]
        if result.exit_code != 0 or not device_base:
            raise RuntimeError(f"无法识别 {phy_name} 的硬件路径，不能安全接管无线网卡。")
        candidates = []
        for line in (snapshot_text or "").splitlines():
            line = line.strip()
            if not line.startswith("wireless.radio"):
                continue
            if ".path=" not in line:
                continue
            left, _, right = line.partition("=")
            radio = left.split(".")[1] if "." in left else ""
            path_base = right.strip().strip("'\"").rstrip("/").split("/")[-1]
            if radio.startswith("radio") and path_base == device_base:
                candidates.append(radio)
        unique = sorted(set(candidates))
        if len(unique) != 1:
            raise RuntimeError(
                f"{phy_name} 无法唯一对应到无线 radio，不能安全接管无线网卡。"
            )
        return unique[0]

    def takeover_phy(self, phy, radio, session_id, cancel_event=None):
        """临时关闭指定 radio 的全部无线接口，返回恢复凭据。

        参数：phy/radio 已由 resolve_radio 唯一确定；session_id 是本次任务 ID。
        返回值：RadioTakeoverRecord。副作用：执行 `wifi down <radio>`；关闭命令返回
        不代表接口瞬间消失，因此轮询约 15 秒确认该 phy 上确无残留业务接口，超时仍
        有残留会先尝试 `wifi up` 回滚再报错，不把半关状态留给用户。
        """

        before = self._phy_interfaces(phy, "read_takeover_before", cancel_event)
        result = self.command_runner.run(
            "wifi_down_radio",
            f"wifi down {quote_argument(radio)}",
            timeout=60,
            cancel_event=cancel_event,
        )
        if result.exit_code != 0 or result.cancelled or result.timed_out:
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(
                f"临时关闭 {radio} 失败：{detail or result.exit_code}。"
                "未改动任何无线配置，可直接重试或更换目标。"
            )
        after = self._wait_phy_interfaces(phy, (), 15, "verify_takeover_down", cancel_event)
        if after:
            rollback_ok = False
            try:
                self.command_runner.run(
                    "wifi_up_rollback",
                    f"wifi up {quote_argument(radio)}",
                    timeout=60,
                    cancel_event=None,
                )
                restored = self._wait_phy_interfaces(
                    phy, tuple(before), 15, "verify_takeover_rollback", None
                )
                rollback_ok = set(restored) == set(before)
            except Exception:
                pass
            if rollback_ok:
                hint = "回滚后原接口已恢复，可直接重试或更换目标。"
            else:
                hint = (
                    f"回滚后原接口未完全恢复，请在路由器上手动执行 `wifi up {radio}` "
                    "并确认客户端重新上线后再试。"
                )
            raise RuntimeError(
                f"{radio} 关闭后仍有接口在线（{', '.join(after)}），已尝试恢复原状。"
                f"{hint}"
            )
        return RadioTakeoverRecord(str(session_id), radio, phy, tuple(before))

    def restore(self, record, cancel_event=None):
        """重新启用接管过的 radio 并校验业务接口回来。

        参数：record 是 takeover_phy 返回的凭据。副作用：执行 `wifi up <radio>`；
        无线接口重建需要数秒，因此轮询约 30 秒核对之前记下的接口名是否重现，缺失
        则抛出带手动恢复命令的异常，调用方必须把原文展示给用户，不得吞掉。
        """

        result = self.command_runner.run(
            "wifi_up_radio",
            f"wifi up {quote_argument(record.radio)}",
            timeout=60,
            cancel_event=cancel_event,
        )
        if result.exit_code != 0 or result.cancelled or result.timed_out:
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(
                f"恢复 {record.radio} 失败：{detail or result.exit_code}。"
                f"请保持设备在线并在路由器上手动执行 `wifi up {record.radio}`，"
                "恢复后检查无线客户端是否重新上线。"
            )
        current = self._wait_phy_interfaces(
            record.phy, record.interfaces, 30, "verify_takeover_restored", cancel_event
        )
        missing = [name for name in record.interfaces if name not in current]
        if missing:
            raise RuntimeError(
                f"{record.radio} 已重新启用，但以下接口未回来：{', '.join(missing)}。"
                f"请在路由器上检查无线状态，必要时手动执行 `wifi up {record.radio}`；"
                "确认客户端重新上线后再继续抓包。"
            )
        return True

    def _wait_phy_interfaces(self, phy, want, timeout_seconds, command_name, cancel_event):
        """轮询 `iw dev` 直到 phy 接口集合符合预期或超时。

        参数：want 是期望的接口名元组（关闭时传空元组，恢复时传接管前记录）；
        timeout_seconds 是总等待秒数。返回值：最后一轮读到的接口元组。关闭验证期望
        为空，dump 多次确认缺失也视为已清空；恢复验证缺失则抛异常。取消时抛
        出取消异常，不返回半截结论。
        """

        deadline = time.monotonic() + max(1, int(timeout_seconds))
        last = ()
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("无线接管等待已取消。")
            last = self._phy_interfaces(
                phy, command_name, cancel_event, missing_as_empty=not want
            )
            # 按集合比较：接口出现顺序不影响结论，避免顺序抖动导致等满超时。
            if set(last) == set(want):
                return last
            if time.monotonic() >= deadline:
                return last
            time.sleep(1)

    def _phy_interfaces(self, phy, command_name, cancel_event, missing_as_empty=False):
        """读取指定 phy 上当前的接口名元组。

        参数 missing_as_empty 为真且完整读取多次确认缺失时，返回空元组（关闭后
        验证期望为空，phy 从 dump 消失同样视为已清空）；否则缺失抛异常并附输出
        摘要。读取自带 sysfs 完整性校验，缺 phy 会自动重读。
        """

        phy_interfaces, _channels, diag = read_iwdev_complete(
            self.command_runner, command_name, cancel_event
        )
        if phy in phy_interfaces:
            return tuple(phy_interfaces[phy])
        if missing_as_empty:
            return ()
        raise RuntimeError(
            f"在路由器上找不到 {phy}，不能安全接管无线网卡。"
            f"本次 `iw dev` 输出摘要：{diag['excerpt'] or '<空>'}。{diag['note']}"
        )
