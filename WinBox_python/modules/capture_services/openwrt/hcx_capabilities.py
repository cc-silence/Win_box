"""hcxdumptool 的只读能力检测和有上游证据的参数策略。"""

import re
from dataclasses import dataclass

from modules.capture_services.openwrt.command_builder import quote_argument


SUPPORT_NOTE = (
    "支持 6.2.4 全局/目标被动及全局 beacon；6.3.5 全局/目标被动。两版均必须使用接收白名单。"
    "6.2.4 为阻止静默标志漏管的 ACK，会漏收接收方属工具内置 16 个随机 OUI 的 M1，"
    "以及重放计数为 0xf000..0xfffe 的 M3；需要这些帧时请使用被动常规握手。"
    "目标 beacon 和 6.3.5 beacon 尚不支持，不会回退全局或更主动的行为。"
    "接收过滤不等于发射过滤；原始包保留，本地结果再次按目标整理。"
    "任务启动时核对精确版本和能力，真实固件/驱动效果仍需验证。"
)


class HcxCompatibilityError(RuntimeError):
    """工具 API 或所选组合无法满足任务承诺，禁止启动或尝试其他参数。"""


@dataclass(frozen=True)
class HcxCapabilities:
    """单次只读检测所得能力；仅沿当前任务调用栈传递，不跨设备缓存。"""

    version: str
    options: frozenset

    def capture_options(self, band, active_beacon=False, filtered=False, bpf_path=None):
        """返回已核实参数；需要 BPF 的组合没有文件路径时禁止构造命令。"""

        if self.version not in {"6.2.4", "6.3.5"}:
            raise HcxCompatibilityError(
                f"hcxdumptool {self.version or '版本未知'} 未经 API 核对，已拒绝启动。"
                + SUPPORT_NOTE + "请核对官方包的版本与帮助输出，不要反复试参数。"
            )
        if active_beacon and (filtered or self.version == "6.3.5"):
            reason = (
                "该版没有旧 active_beacon API，默认 wildcard beacon 不能替代用户要求的行为。"
                if self.version == "6.3.5" else
                "active_beacon 在启动及跳频时发送全局开放/隐藏信标，接收 BPF 不能约束这些发射。"
            )
            raise HcxCompatibilityError(
                f"hcxdumptool {self.version} 主动 beacon 组合暂不支持：{reason}"
                "已拒绝启动并保留设置；可手动关闭该开关后使用已支持的被动组合。"
            )
        if band not in {"2.4G", "5G"}:
            raise HcxCompatibilityError("PMKID 频段无效，请重新选择 2.4G 或 5G。")
        # 依据官方标签 hcxdumptool.c 的 usage/getopt 和发送路径，不按版本区间推断。
        required = {"-i", "-o", "-s", "--silent", "--enable_status"}
        arguments = ("-s", "2" if band == "2.4G" else "3", "--silent", "--enable_status=15")
        output = "-o"
        if active_beacon:
            # SILENT=7 disables AP/client interaction; beaconactiveflag is independent.
            required.add("--active_beacon")
            arguments += ("--active_beacon",)
        if self.version == "6.3.5":
            channels = range(1, 14) if band == "2.4G" else (
                36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112, 116,
                120, 124, 128, 132, 136, 140, 144, 149, 153, 157, 161, 165,
            )
            suffix = "a" if band == "2.4G" else "b"
            output = "-w"
            arguments = ("-c", ",".join(f"{c}{suffix}" for c in channels),
                         "--attemptapmax=0", "--attemptclientmax=0", "--disable_beacon")
            required = {"-i", "-w", "-c", "--attemptapmax", "--attemptclientmax", "--disable_beacon"}
        if not bpf_path:
            raise HcxCompatibilityError("此组合必须使用已生成的接收 BPF；禁止无过滤启动。")
        option = "--bpfc" if self.version == "6.2.4" else "--bpf"
        required.add(option)
        arguments += (f"{option}={bpf_path}",)
        missing = required - self.options
        if missing:
            raise HcxCompatibilityError(
                f"hcxdumptool {self.version} 帮助输出缺少所需能力：{', '.join(sorted(missing))}。"
                "已拒绝启动；请核对官方包是否有裁剪或不同 API，不会尝试其他参数。"
            )
        return (output, *arguments)


def read_hcx_capabilities(command_runner, cancel_event=None):
    """后台执行一次帮助查询，严格处理取消/失败；不初始化无线接口、不缓存结果。"""

    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("hcxdumptool 能力检测已取消。")
    result = command_runner.run(
        "hcxdumptool_capabilities", "hcxdumptool -h", timeout=10, cancel_event=cancel_event,
    )
    if result.cancelled or (cancel_event is not None and cancel_event.is_set()):
        raise RuntimeError("hcxdumptool 能力检测已取消。")
    if result.timed_out:
        raise RuntimeError("hcxdumptool 能力检测超时，已停止；请检查连接和设备负载。")
    if result.exit_code != 0:
        raise RuntimeError(
            f"hcxdumptool 帮助查询失败（退出码 {result.exit_code}）；"
            "请检查路由器上的官方包是否可执行及其运行库，未启动无线任务。"
        )
    text = (result.stdout or "") + "\n" + (result.stderr or "")
    versions = set(re.findall(r"(?m)^hcxdumptool[ \t]+(\d+\.\d+\.\d+)[ \t]+\(C\)", text))
    if len(versions) != 1:
        raise HcxCompatibilityError(
            "hcxdumptool 版本未知或身份输出冲突，已拒绝启动；请核对官方包的帮助输出。"
        )
    options = frozenset(re.findall(r"(?m)^[ \t]*(--[a-z_]+|-[A-Za-z])(?=[ \t=<:]|$)", text))
    return HcxCapabilities(versions.pop(), options)


def hcx_capture_command(interface, output, options):
    """自检和正式采集共享构造器，仅输出位置不同；动态路径按 POSIX 引用。"""

    return " ".join(quote_argument(value) for value in (
        "hcxdumptool", "-i", interface, options[0], str(output), *options[1:],
    ))
