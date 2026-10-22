"""无线管理后台执行器：原生扫描、一次认证、系统回滚及白名单保存。"""
from dataclasses import asdict, replace
import hashlib
import json
import re
import secrets
import threading
import time

from .signal_manager import RouterSignalManager, SignalError
from .signal_commands import SIGNAL_PACKAGES
from .signal_package_feed import default_cache_dir
from .wireless_setup_commands import PROBE, wireless_command
from .wireless_setup_models import WirelessEnvironment, WirelessRequest, parse_scan, validate_request

_SAFE_PACKAGES = frozenset((*SIGNAL_PACKAGES, "iw", "wpa-cli", "rpcd", "rpcd-mod-iwinfo"))


def supports_interfaces(capabilities, access_points, stations):
    """按同一条驱动组合的分组容量判断，不把不同组合拼成不存在的能力。"""
    modes = capabilities.split("Supported interface modes:", 1)
    if len(modes) != 2:
        return False
    supported = modes[1].split("Band ", 1)[0].split("valid interface combinations:", 1)[0]
    if access_points and not re.search(r"(?m)^\s*\* AP\s*$", supported):
        return False
    if stations and not re.search(r"(?m)^\s*\* managed\s*$", supported):
        return False
    if access_points + stations <= 1:
        return True
    if "valid interface combinations:" not in capabilities:
        return False
    area = capabilities.split("valid interface combinations:", 1)[1]
    for combination in re.split(r"\n\s*\*\s*(?=#\{)", area):
        groups = re.findall(r"#\{\s*([^}]+)\s*\}\s*<=\s*(\d+)", combination)
        total = re.search(r"total\s*<=\s*(\d+)", combination)
        if not groups or not total or access_points + stations > int(total[1]):
            continue
        found_ap = not access_points
        found_sta = not stations
        fits = True
        for names, limit in groups:
            names = {part.strip() for part in names.split(",")}
            count = access_points * ("AP" in names) + stations * ("managed" in names)
            found_ap |= "AP" in names
            found_sta |= "managed" in names
            fits &= count <= int(limit)
        if found_ap and found_sta and fits:
            return True
    return False


class WirelessSetupManager:
    """所有远程工作只在 worker 内执行；构造时不连接设备。"""
    def __init__(self, runner):
        self.runner = runner
        self.signal = RouterSignalManager(runner)
        self._proof = None

    def _call(self, action, cancel, *, timeout=25, **values):
        """只解析结构化白名单响应，错误不携带密码或设备原始正文。"""
        command = wireless_command(action, self.signal._lua_bin, **values)
        text = self.signal._execute("wireless_setup_" + action, command, timeout, cancel)
        try:
            result = json.loads(text)
            if result.get("ok") is not True:
                code = str(result.get("code", "internal"))
                messages = {"changed": "配置已经变化，请关闭其他管理工具并重新读取。",
                            "pending": "路由器有未提交的设置，请先提交或撤销后重试。",
                            "zone": "没有找到指定的外网防火墙区域，请在其他设置中选择。",
                            "network": "无法唯一识别网络接口，请刷新并选择现有网络。",
                            "shared_network": "这条中继共用了局域网或其他无线接口的网络，不能直接改成上级出口；请重新扫描加入独立连接。",
                            "password": "缺少可用密码，请重新输入。",
                            "recovery": "系统回滚结果未确认，请等待 90 秒后重新登录核对。"}
                raise SignalError(code, messages.get(code, "路由器无线管理请求失败（" + re.sub(r"[^a-zA-Z0-9_.-]", "", code)[:90] + "），请检查组件及权限。"))
            if not isinstance(result.get("result"), dict):
                raise ValueError()
            return result["result"]
        except (ValueError, TypeError, AttributeError):
            raise SignalError("response", "无线管理返回了不完整的数据，请重新读取。") from None

    def inspect(self, cancel):
        """只读检测程序、库、管理服务、网卡能力与无密码配置。"""
        base = self.signal.probe_dependencies(cancel)
        self.signal._lua_bin = base.get("lua_bin") or "lua"
        text = self.signal._execute("wireless_setup_probe", PROBE, 20, cancel)
        flags = {}
        expected = {"uci", "ubus", "iw", "wpa_cli", "hostapd", "wpa_supplicant", "rpcd",
                    "bus_uci", "bus_session", "bus_iwinfo", "bus_network.wireless",
                    "iwinfo_module", "rollback", "ap_sae", "ap_acs", "ap_11ac", "ap_11ax", "ap_11be", "sta_sae"}
        for line in text.splitlines():
            key, sep, value = line.partition("=")
            if sep and key in expected and value in ("0", "1") and key not in flags:
                flags[key] = value == "1"
        if set(flags) != expected:
            raise SignalError("probe", "无线组件检测响应不完整，未推测缺失项或开始安装。")
        missing = []
        for key, package in (("lua", "lua"), ("uci", "libuci-lua"), ("ubus", "libubus-lua"), ("jsonc", "luci-lib-jsonc")):
            if not base[key]:
                missing.append(package)
        for key, package in (("iw", "iw"), ("wpa_cli", "wpa-cli"), ("rpcd", "rpcd")):
            if not flags[key]:
                missing.append(package)
        if not flags["iwinfo_module"] and not flags["bus_iwinfo"]:
            missing.append("rpcd-mod-iwinfo")
        issues = []
        if not base["root"]:
            issues.append("需要路由器管理员权限才能应用和回滚设置。")
        if not base["sha256sum"]:
            issues.append("系统缺少配置校验工具，无法安全修改。")
        for key, text in (("uci", "缺少系统配置工具，无法安全修改无线。"),
                          ("ubus", "缺少系统管理总线，无法读取实际状态。"),
                          ("hostapd", "缺少发射信号组件，不自动替换系统无线软件。"),
                          ("wpa_supplicant", "缺少上级网络认证组件，不自动替换系统无线软件。"),
                          ("bus_network.wireless", "无线管理服务不可用，请核对固件和无线驱动。")):
            if not flags[key]:
                issues.append(text)
        if flags["rpcd"]:
            if not flags["bus_uci"] or not flags["bus_session"] or not flags["rollback"]:
                issues.append("当前管理服务未提供完整的配置回滚接口，请核对 rpcd 组件。")
            if flags["iwinfo_module"] and not flags["bus_iwinfo"]:
                issues.append("无线信息组件已安装但未加载，请重启管理服务后重新检测。")
        data = {"reload_needed": bool(flags["rpcd"] and (not flags["bus_uci"] or not flags["bus_session"] or flags["iwinfo_module"] and not flags["bus_iwinfo"]))}
        if not missing and not issues:
            data = self._call("inspect", cancel, timeout=40)
            if not re.fullmatch(r"[a-fA-F0-9]{192}", str(data.get("revision", ""))):
                raise SignalError("response", "设备配置版本标记无效。")
            for key in ("radios", "rows", "networks", "zones", "active"):
                if data.get(key) == {}:
                    data[key] = []
                if not isinstance(data.get(key), list) or len(data[key]) > 512:
                    raise SignalError("response", "设备配置清单结构或大小异常。")
            data["features"] = {key: flags[key] for key in ("ap_sae", "ap_acs", "ap_11ac", "ap_11ax", "ap_11be", "sta_sae")}
            for radio in data["radios"]:
                radio["htmodes"] = [mode for mode in radio.get("htmodes", []) if
                    not ((mode.startswith("VHT") and not flags["ap_11ac"]) or
                         (mode.startswith("HE") and not flags["ap_11ax"]) or
                         (mode.startswith("EHT") and not flags["ap_11be"]))]
            if not data["radios"]:
                issues.append("未发现无线网卡，请检查驱动或无线硬件。")
        fingerprint = str(getattr(getattr(self.runner, "ssh_client", None), "host_fingerprint", "") or "")
        return WirelessEnvironment(tuple(dict.fromkeys(missing)), tuple(issues), data, fingerprint)

    def install(self, approved, device, cancel, message):
        """重新核实后只补确认单中的缺项；包管理器预演拒绝升降级和替换。"""
        from .dependency_manager import OpenWrtDependencyManager
        before = self.inspect(cancel)
        wanted = tuple(package for package in before.missing if package in approved)
        if set(approved) - _SAFE_PACKAGES or set(before.missing) - set(approved):
            raise SignalError("changed", "检测到新的缺失项，请重新查看安装清单。")
        if not wanted:
            return before
        installer = OpenWrtDependencyManager(self.runner)
        message("仅补充缺少的无线管理组件，保留已有无线软件。", "info")
        try:
            installer._install_online(wanted, cancel, message)
        except SignalError as exc:
            if exc.code != "offline_retry":
                raise
            message("路由器不能联网，改由本机下载缺少的组件。", "warning")
            installer._install_offline(wanted, device, default_cache_dir(),
                                       bool(getattr(device, "sftp_available", False)), cancel, message)
        after = self.inspect(cancel)
        if after.data.get("reload_needed") and set(wanted) & {"rpcd", "rpcd-mod-iwinfo"}:
            message("重新加载新增的路由器管理组件；网页会话可能需要重新登录。", "info")
            command = """test -x /etc/init.d/rpcd || exit 1
/etc/init.d/rpcd restart >/dev/null 2>&1 || exit 1
for attempt in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
 ready=1
 for object in uci session iwinfo;do
  ubus list "$object" 2>/dev/null | grep -Fx "$object" >/dev/null || ready=0
 done
 test "$ready" = 1 && exit 0
 sleep 1
done
exit 1
"""
            self.signal._execute("wireless_setup_reload", command, 25, cancel)
            after = self.inspect(cancel)
        return after

    def scan(self, seconds, cancel, message):
        """在有效扫描时长内原生扫描各已运行射频，不创建监听接口或修改配置。"""
        if type(seconds) is not int or not 5 <= seconds <= 120:
            raise ValueError("扫描时间需要在 5 到 120 秒之间。")
        env = self.inspect(cancel)
        self._require_ready(env)
        radios = [r for r in env.data["radios"] if r.get("interfaces")]
        if not radios:
            raise SignalError("radio", "没有正在运行的无线接口，请先启用一块网卡再扫描。")
        deadline = time.monotonic() + seconds
        networks = {}
        completed = set()
        failures = []
        while time.monotonic() < deadline:
            for radio in radios:
                if cancel.is_set():
                    raise InterruptedError("扫描已取消。")
                remaining = deadline - time.monotonic()
                if remaining < 1:
                    break
                try:
                    result = self._call("scan", cancel, timeout=max(1, min(20, remaining)),
                                        interface=radio["interfaces"][0])
                    for network in parse_scan(result.get("results", []), radio["name"]):
                        networks[(network.radio, network.bssid)] = network
                    completed.add(radio["name"])
                except SignalError as exc:
                    if exc.code in ("cancelled", "disconnected", "transport"):
                        raise
                    failures.append(str(exc))
            if cancel.wait(min(1, max(0, deadline-time.monotonic()))):
                raise InterruptedError("扫描已取消。")
        if not completed:
            raise SignalError("scan", failures[0] if failures else "扫描时间内未完成读取，请延长时间后重试。")
        if failures or len(completed) < len(radios):
            message("部分网卡未完成扫描，已显示其他网卡的实际结果。", "warning")
        return tuple(sorted(networks.values(), key=lambda n: n.power if n.power is not None else -999, reverse=True))

    @staticmethod
    def _require_ready(env):
        if not env.ready:
            raise SignalError("dependencies", "无线设置环境未就绪，请先检测并处理缺少的组件。")

    @staticmethod
    def _radio(env, name):
        values = [r for r in env.data["radios"] if r.get("name") == name]
        if len(values) != 1 or not re.fullmatch(r"phy\d+", str(values[0].get("phy", ""))):
            raise SignalError("radio", "无法唯一识别所选无线硬件，未按编号猜测，请刷新。")
        return values[0]

    def _wait_ready(self, request, section, cancel, bssid=""):
        """认证只看 COMPLETED 和所选接入点，不要求 IPv4 或访问外网。"""
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if cancel.is_set():
                raise InterruptedError("无线操作已取消。")
            status = self._call("status", cancel, radio=request.radio, section=section, mode=request.mode, timeout=8)
            if status.get("ready") is True and (not bssid or str(status.get("bssid", "")).lower() == bssid.lower()):
                return
            if cancel.wait(1):
                raise InterruptedError("无线操作已取消。")
        raise SignalError("authentication", "未在时限内确认信号启动，请检查信道、加密及驱动兼容性。" if request.mode == "ap" else "未在时限内完成无线连接；请检查密码、信号强度及加密兼容性，不能据此断定密码错误。")

    def _restore(self, sid, env, radio):
        """取消也给恢复独立期限；断线时由设备端 90 秒回滚保护兜底。"""
        cleanup = threading.Event()
        self._call("finish", cleanup, sid=sid, confirm=False, unapplied=True, timeout=15)
        wanted = {r["section"] for r in env.data["rows"] if r.get("device") == radio} & set(env.data["active"])
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            revision = self._call("revision", cleanup, timeout=8).get("revision")
            active = self._call("runtime", cleanup, radio=radio, timeout=8).get("active", [])
            if revision == env.data["revision"] and wanted.issubset(set(active)):
                return
            cleanup.wait(1)
        raise SignalError("recovery", "原配置恢复或无线重新运行尚未确认，请等待系统回滚后重新登录核对。")

    def _transaction(self, request, env, cancel, *, temporary, bssid=""):
        """只用系统独立会话暂存；确认前失败或取消均回滚，不回退裸写配置。"""
        self._require_ready(env)
        self._radio(env, request.radio)
        sid = self._call("session", cancel).get("sid", "")
        if not re.fullmatch(r"[a-fA-F0-9]{32}", sid):
            raise SignalError("session", "未能建立安全的配置会话。")
        error = None
        confirmed = False
        try:
            result = self._call("stage", cancel, timeout=30, sid=sid, token=secrets.token_hex(8),
                                revision=env.data["revision"], values=asdict(request), temporary=temporary)
            self._wait_ready(request, result["section"], cancel, bssid)
            if not temporary:
                if cancel.is_set():
                    raise InterruptedError("保存已取消。")
                self._call("finish", cancel, sid=sid, confirm=True, unapplied=False, timeout=10)
                confirmed = True
                return {"section": result["section"], "network": result["network"]}
        except Exception as exc:
            error = exc
        finally:
            if not confirmed:
                try:
                    self._restore(sid, env, request.radio)
                except Exception as recovery:
                    raise SignalError("recovery", "操作未能确认完成；恢复状态也未确认。请等待 90 秒后重新登录核对，勿连续重试。") from recovery
        if error is not None:
            raise error
        return {"verified": True}

    def verify(self, network, password, cancel, message):
        """只验证一个明确目标；成功后先恢复原网络，再签发短期内存凭据。"""
        self._proof = None
        if network.reason:
            raise ValueError(network.reason)
        env = self.inspect(cancel)
        self._require_ready(env)
        if network.encryption == "sae-mixed" and not env.data["features"]["sta_sae"]:
            network = replace(network, encryption="psk2")
        if network.encryption == "sae" and not env.data["features"]["sta_sae"]:
            raise SignalError("capability", "当前无线组件不支持 WPA3 连接；不会自动替换现有无线软件。")
        request = validate_request(WirelessRequest("sta", network.radio, network.ssid, password,
                                    options={"encryption": network.encryption, "bssid": network.bssid, **({"channel": str(network.channel)} if network.channel else {})}))
        radio = self._radio(env, network.radio)
        band = {"2.4G": "2g", "5G": "5g", "6G": "6g", "2g": "2g", "5g": "5g", "6g": "6g"}.get(network.band)
        configured_band = radio.get("band")
        if not configured_band:
            configured_band = {"11g": "2g", "11b": "2g", "11a": "5g"}.get(radio.get("hwmode"))
        if configured_band and band and configured_band != band:
            raise SignalError("capability", "所选网卡当前频段与上级信号不同，请使用相同频段的网卡扫描；不会暗中切换整块网卡的频段。")
        if not supports_interfaces(radio.get("capabilities", ""), 0, 1):
            raise SignalError("capability", "所选无线驱动未确认支持连接上级网络。")
        message("正在验证无线认证，完成后先恢复原有信号。", "info")
        self._transaction(request, env, cancel, temporary=True, bssid=network.bssid)
        token = secrets.token_hex(16)
        self._proof = (token, env.fingerprint, self._digest(request), time.monotonic()+300, network)
        return {"token": token, "network": network}

    @staticmethod
    def _digest(request):
        return hashlib.sha256(json.dumps([request.radio, request.ssid, request.password,
            request.options.get("encryption")], ensure_ascii=True).encode()).digest()

    def save(self, request, cancel, message):
        """应用白名单字段并核实运行状态；原来的高级值只在显式修改时才改变。"""
        request = validate_request(request)
        env = self.inspect(cancel)
        self._require_ready(env)
        if request.revision and request.revision != env.data["revision"]:
            raise SignalError("changed", "配置已在编辑期间变化，请重新检测并打开设置。")
        radio = self._radio(env, request.radio)
        others = [r for r in env.data["rows"] if r.get("device") == request.radio and
                  r.get("section") != request.section and r.get("disabled") != "1"]
        ap_count = sum(r.get("mode") == "ap" for r in others) + (request.mode == "ap")
        sta_count = 1 if request.mode == "sta" else sum(r.get("mode") == "sta" for r in others)
        if any(r.get("mode") not in ("ap", "sta") for r in others):
            raise SignalError("capability", "所选网卡还有其他模式的接口，当前无法确认组合能力，请使用另一块网卡。")
        if not supports_interfaces(radio.get("capabilities", ""), ap_count, int(sta_count)):
            raise SignalError("capability", "驱动未确认支持这组同时发射和连接的接口，请选择另一块网卡。")
        if request.mode == "sta" and (not request.section or request.password):
            proof = self._proof
            if (not proof or proof[0] != request.verification or proof[1] != env.fingerprint or
                    proof[2] != self._digest(request) or time.monotonic() > proof[3] or
                    request.options.get("bssid") not in (None, "", proof[4].bssid)):
                raise SignalError("verification", "连接目标或密码已变化，或验证已过期；请先重新验证连接。")
        encryption = request.options.get("encryption", "psk2")
        if encryption in ("sae", "sae-mixed") and not env.data["features"]["ap_sae" if request.mode == "ap" else "sta_sae"]:
            raise SignalError("capability", "当前无线组件未提供所选 WPA3 加密方式，请重新选择；不会自动替换无线软件。")
        if request.mode == "ap" and radio.get("band") == "6g" and encryption != "sae":
            raise ValueError("6G 信号需要 WPA3 加密，请选择设备支持的 WPA3 模式。")
        if request.mode == "ap" and request.options.get("channel") == "auto" and not env.data["features"]["ap_acs"]:
            raise ValueError("当前无线组件不支持自动选信道，请选择具体信道。")
        channels = [str(c.get("channel")) for c in radio.get("channels", []) if request.mode == "sta" or not c.get("restricted")]
        if "channel" in request.options and request.options["channel"] not in (*channels, "auto"):
            raise ValueError("所选信道不在设备当前允许的范围内。")
        if "htmode" in request.options and request.options["htmode"] not in radio.get("htmodes", []):
            raise ValueError("所选带宽不在设备支持的范围内。")
        if "country" in request.options and request.options["country"] not in [c.get("iso3166", c.get("code")) for c in radio.get("countries", [])]:
            raise ValueError("所选地区不在设备支持范围内。")
        if "txpower" in request.options and str(request.options["txpower"]) not in [str(p.get("dbm")) for p in radio.get("powers", [])]:
            raise ValueError("所选发射功率不在设备当前允许范围内。")
        message("正在应用设置并核实无线运行状态；连接验证不检查外网。", "info")
        result = self._transaction(request, env, cancel, temporary=False,
            bssid=request.options.get("bssid", "") if request.mode=="sta" else "")
        self._proof = None
        return result
