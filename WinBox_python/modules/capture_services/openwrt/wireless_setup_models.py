"""无线设置的数据边界；密码不参与对象展示、日志和持久化。"""
from dataclasses import dataclass, field
import ipaddress
import re


@dataclass(frozen=True)
class WirelessNetwork:
    """一次原生扫描发现的接入点，绑定实际扫描网卡。"""
    radio: str
    bssid: str
    ssid: str
    channel: int | None
    band: str
    power: int | None
    encryption: str
    reason: str = ""


@dataclass(frozen=True)
class WirelessEnvironment:
    """当前连接的检测结果；就绪仅代表管理环境，不代表真实连接已验证。"""
    missing: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()
    data: dict = field(default_factory=dict)
    fingerprint: str = ""

    @property
    def ready(self):
        return not self.missing and not self.issues and bool(self.data)


@dataclass(frozen=True)
class WirelessRequest:
    """冻结一次保存请求；字段白名单必须在界面和执行器两处一致校验。"""
    mode: str
    radio: str
    ssid: str
    password: str = field(default="", repr=False)
    section: str = ""
    label: str = ""
    options: dict = field(default_factory=dict)
    verification: str = field(default="", repr=False)
    revision: str = ""


@dataclass(frozen=True)
class WirelessTaskResult:
    """后台结果不携带密码或管理会话凭据。"""
    action: str
    value: object = None
    error: str = ""


@dataclass(frozen=True)
class WirelessState:
    """页面可回放的环境、扫描和任务状态，不保存输入密码。"""
    environment: WirelessEnvironment | None = None
    networks: tuple[WirelessNetwork, ...] = ()
    busy: bool = False
    action: str = ""
    detail: str = "登录后自动检测无线设置环境。"


_NAMES = re.compile(r"[A-Za-z0-9_]+")
_MAC = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")
AP_OPTIONS = frozenset(("encryption", "hidden", "isolate", "maxassoc", "channel", "htmode", "country", "txpower", "network", "wmm", "ieee80211w", "dtim_period", "beacon_int"))
STA_OPTIONS = frozenset(("encryption", "bssid", "proto", "ipaddr", "netmask", "gateway", "dns", "metric", "zone", "channel"))


def validate_request(request):
    """拒绝额外字段、无效编码和危险配置值；不执行任何远端动作。"""
    if request.mode not in ("ap", "sta") or not _NAMES.fullmatch(request.radio):
        raise ValueError("无线网卡或模式无效，请重新读取配置。")
    if request.section and not _NAMES.fullmatch(request.section):
        raise ValueError("不能稳定定位这条配置，请刷新后重试。")
    if not request.ssid or len(request.ssid.encode("utf-8")) > 32 or any(ord(c) < 32 for c in request.ssid):
        raise ValueError("Wi-Fi 名称需要为 1 到 32 个 UTF-8 字节，不能含换行或控制字符。")
    if len(request.label) > 128 or any(ord(c) < 32 for c in request.label):
        raise ValueError("备注最多 128 个字符，不能含控制字符。")
    if request.revision and not re.fullmatch(r"[a-fA-F0-9]{192}", request.revision):
        raise ValueError("配置版本标记无效，请重新打开设置。")
    allowed = AP_OPTIONS if request.mode == "ap" else STA_OPTIONS
    if not isinstance(request.options, dict) or set(request.options) - allowed:
        raise ValueError("存在不支持的设置项，未提交配置。")
    encryption = request.options.get("encryption", "psk2")
    if encryption not in ("psk2", "sae", "sae-mixed", "none"):
        raise ValueError("当前只支持开放网络和 WPA2/WPA3 个人网络。")
    password = request.password
    if password or not request.section:
        length = len(password.encode("utf-8"))
        if encryption != "none" and not (8 <= length <= 63 or encryption == "psk2" and re.fullmatch(r"[0-9A-Fa-f]{64}", password)):
            raise ValueError("请输入 8 到 63 字节的密码；WPA2 也支持 64 位十六进制密钥。")
    if any(ord(c) < 32 or ord(c) == 127 for c in password):
        raise ValueError("密码不能含换行或控制字符。")
    options = request.options
    for key in ("hidden", "isolate", "wmm"):
        if key in options and options[key] not in ("0", "1"):
            raise ValueError("无线开关值无效。")
    if "ieee80211w" in options and options["ieee80211w"] not in ("0", "1", "2"):
        raise ValueError("管理帧保护值无效。")
    if encryption == "sae" and options.get("ieee80211w") in ("0", "1"):
        raise ValueError("WPA3 个人版需要强制管理帧保护。")
    for key, low, high in (("dtim_period", 1, 255), ("beacon_int", 15, 65535), ("maxassoc", 1, 512), ("metric", 0, 65535), ("txpower", 0, 40)):
        if key in options and (not str(options[key]).isdigit() or not low <= int(options[key]) <= high):
            raise ValueError("数字设置超出支持范围：" + key)
    if "channel" in options and options["channel"] != "auto" and not str(options["channel"]).isdigit():
        raise ValueError("无线信道无效。")
    if "htmode" in options and not re.fullmatch(r"(?:NOHT|(?:HT|VHT|HE|EHT)(?:20|40|80|160|320))", str(options["htmode"])):
        raise ValueError("无线带宽模式无效。")
    if "country" in options and not re.fullmatch(r"[A-Z]{2}", str(options["country"])):
        raise ValueError("使用地区无效。")
    for key in ("network", "zone"):
        if key in options and not _NAMES.fullmatch(str(options[key])):
            raise ValueError("网络或防火墙区域名称无效。")
    if options.get("bssid") and not _MAC.fullmatch(str(options["bssid"])):
        raise ValueError("接入点地址无效。")
    if "proto" in options and options["proto"] not in ("dhcp", "static"):
        raise ValueError("地址获取方式无效。")
    if options.get("proto") == "static":
        ipaddress.IPv4Address(options.get("ipaddr", ""))
        ipaddress.IPv4Network("0.0.0.0/" + options.get("netmask", ""))
    for key in ("gateway", "dns"):
        if options.get(key):
            for address in str(options[key]).split():
                ipaddress.ip_address(address)
    return request


def parse_scan(rows, radio):
    """严格解析原生扫描，企业认证和隐藏网络保留在表内但说明不可加入原因。"""
    if rows == {}:
        rows = []
    if not isinstance(rows, list) or len(rows) > 1024:
        raise ValueError("扫描响应结构或大小异常。")
    result = []
    for row in rows:
        if not isinstance(row, dict) or not _MAC.fullmatch(str(row.get("bssid", ""))):
            raise ValueError("扫描返回无效接入点地址。")
        ssid = row.get("ssid", "")
        if not isinstance(ssid, str) or len(ssid.encode("utf-8")) > 32:
            raise ValueError("扫描返回无效无线名称。")
        channel = row.get("channel")
        if type(channel) is not int or not 1 <= channel <= 233:
            raise ValueError("扫描返回无效信道。")
        mhz = row.get("mhz", 0)
        band = "6G" if 5925 <= mhz <= 7125 else "5G" if 4900 <= mhz < 5925 else "2.4G" if 2400 <= mhz <= 2500 else {2: "2.4G", 5: "5G", 6: "6G"}.get(row.get("band"), "")
        if not band:
            raise ValueError("无法核实扫描信号所属频段。")
        enc = row.get("encryption", {})
        if not isinstance(enc, dict):
            raise ValueError("扫描返回无效加密信息。")
        auth = enc.get("authentication", [])
        versions = enc.get("wpa", [])
        code = "none" if enc.get("enabled") is False else "sae-mixed" if "sae" in auth and "psk" in auth else "sae" if "sae" in auth else "psk2" if "psk" in auth and 2 in versions else ""
        reason = "隐藏网络需要先明确名称，暂不从扫描结果加入。" if not ssid else "暂不支持此加密或企业认证方式。" if not code else ""
        power = row.get("signal")
        if type(power) is int and power > 2147483647:
            power -= 4294967296
        if power is not None and (type(power) is not int or not -150 <= power <= 0):
            power = None
        result.append(WirelessNetwork(radio, row["bssid"].lower(), ssid, channel, band, power, code, reason))
    return tuple(result)
