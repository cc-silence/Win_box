"""路由器信号管理执行边界；不依赖 Qt 或页面。"""

import json
import re
import time
from uuid import uuid4

from .signal_commands import (
    _LUA_BINS,
    SIGNAL_PACKAGES,
    signal_command,
    signal_install_command,
    signal_probe_command,
)
from .signal_models import RouterSignal, SignalInventory


class SignalError(RuntimeError):
    """携带路由器错误码的执行失败；仍是 RuntimeError，兼容旧调用方。"""

    def __init__(self, code, message):
        """保存 code 供服务层分支，界面只展示 message。"""
        super().__init__(message)
        self.code = code or "internal"


_REASONS = {
    "mode": "此无线模式不支持启停，仅展示配置。",
    "anonymous": "匿名配置不能稳定定位；请在路由器管理界面处理。",
    "radio": "父 radio 无法唯一识别，请检查无线配置。",
    "disabled": "disabled 字段不是标准 0/1，拒绝猜测。",
}
_ERRORS = {
    "dependencies": "缺少 lua、Lua uci/ubus 或 luci.jsonc；请由管理员安装对应 OpenWrt 软件包后刷新。",
    "read": "无法完整读取 wireless；请检查读取权限及 sha256sum 工具。",
    "pending": "wireless 存在未提交 UCI 改动；请先在原管理工具中提交或撤销后刷新。",
    "runtime": "ubus 无线运行状态不可用；请检查 ubus 权限与 netifd 服务。",
    "changed": "wireless 与读取时不一致；请关闭其他配置工具并刷新后重试。",
    "unsupported": "配置类型或定位方式不支持；请在路由器管理界面处理。",
    "parent_disabled": "父 radio 已禁用；本功能不会自动开启父 radio，请在路由器管理界面处理。",
    "backup": "路由器备份创建或副本核对失败；请检查 /etc 权限、剩余空间和符号链接，未授权继续写入。",
    "write": "隔离 UCI 写入失败；请检查配置权限，刷新后核对状态。",
    "commit": "UCI 提交未确认；请重连并核对配置，不要连续点击启停。",
    "unconfirmed": "配置可能已提交，但重载或一致性核实失败；请重连并刷新核对。",
    "locked": "设备上仍有信号管理任务锁；请等待任务结束，遗留锁须由管理员确认无任务后清理。",
    "internal": "设备返回不支持的结构或内部错误；请在路由器管理界面检查，不继续修改。",
}


class RouterSignalManager:
    """复用已连接的 command_runner，后台读取或修改单个无线配置。"""

    def __init__(self, command_runner):
        """注入短命令执行器；构造不连接设备、不修改配置。"""
        self.runner = command_runner
        self._lua_bin = "lua"

    def probe_dependencies(self, cancel_event):
        """纯 shell 探针：逐项返回 lua/uci/ubus/jsonc/sha256sum 是否可用。

        不依赖 lua 也能运行；输出只含固定键和 0/1，不解析敏感内容。
        """
        try:
            data = json.loads(self._execute(
                "router_signal_probe", signal_probe_command(), 20, cancel_event,
            ))
            result = data["result"]
            flags = {key: result[key] for key in ("lua", "uci", "ubus", "jsonc", "sha256sum")}
            if any(type(value) is not int or value not in (0, 1) for value in flags.values()):
                raise ValueError()
            lua_bin = result.get("lua_bin", "")
            if type(lua_bin) is not str or (lua_bin and lua_bin not in _LUA_BINS):
                raise ValueError()
            return {key: bool(value) for key, value in flags.items()} | {"lua_bin": lua_bin}
        except (ValueError, TypeError, KeyError, AttributeError):
            raise SignalError("internal", "路由器依赖探针响应异常；请检查连接后刷新。") from None

    def install_dependencies(self, cancel_event):
        """确认后安装白名单信号依赖，装完复测；缺项仍在则诚实报错。

        包名写死 4 个，不拼用户输入；需要路由器联网、opkg 无锁、有剩余空间。
        """
        before = self.probe_dependencies(cancel_event)
        if all(before[key] for key in ("lua", "uci", "ubus", "jsonc")):
            return before
        self._execute(
            "router_signal_install", signal_install_command(), 240, cancel_event,
        )
        after = self.probe_dependencies(cancel_event)
        missing = [key for key in ("lua", "uci", "ubus", "jsonc") if not after[key]]
        if missing:
            raise SignalError(
                "dependencies",
                "依赖安装后仍缺少：" + "、".join(missing) + "；请检查路由器联网、软件源和剩余空间后重试。",
            )
        return after

    def read(self, cancel_event):
        """后台读取全部 wifi-iface，包括禁用项；只返回白名单，不写本地文件。"""
        data = self._run("read", cancel_event)
        try:
            revision = data["revision"]
            if not isinstance(revision, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", revision):
                raise ValueError()
            source = data["rows"]
            # luci.jsonc 将空 Lua 表编码为对象；只允许空对象代表空列表。
            if source == {}:
                source = []
            if not isinstance(source, list) or len(source) > 512:
                raise ValueError()
            rows = []
            for item in source:
                fields = ("section", "ssid", "mode", "radio", "band", "running", "reason")
                if not isinstance(item, dict) or any(type(item.get(k)) is not str for k in fields):
                    raise ValueError()
                if any(len(item[k]) > 256 for k in fields):
                    raise ValueError()
                if any(type(item.get(k)) is not bool for k in ("disabled", "radio_disabled")):
                    raise ValueError()
                if item["running"] not in {"active", "inactive", "unknown"}:
                    raise ValueError()
                reason = _REASONS.get(item["reason"], "设备返回不支持的配置，请在路由器管理界面处理。") if item["reason"] else ""
                if item["mode"] not in {"ap", "sta"}:
                    reason = _REASONS["mode"]
                if not re.fullmatch(r"[A-Za-z0-9_]+", item["section"]):
                    reason = _REASONS["anonymous"]
                rows.append(RouterSignal(
                    item["section"], item["ssid"], item["mode"], item["radio"], item["band"],
                    item["disabled"], item["radio_disabled"], item["running"], reason,
                ))
            if len({row.section for row in rows}) != len(rows):
                raise ValueError()
            return SignalInventory(tuple(rows), revision)
        except (KeyError, TypeError, ValueError):
            raise SignalError("internal", "路由器无线清单结构不完整；请检查固件支持并重新刷新。") from None

    def change(self, inventory, section, enabled, cancel_event):
        """后台修改一个 disabled 并有限轮询核实；失败不自动覆盖回滚其他配置。

        原始备份保存在路由器 /etc/winbox-wireless-backups/<token>/wireless，权限 600。
        取消、断连或超时均可能发生在提交之后，因此不能报告已撤销。
        """
        row = next((r for r in inventory.rows if r.section == section), None)
        if row is None or row.reason or type(enabled) is not bool:
            raise SignalError("unsupported", "无线配置不支持操作；请刷新后在路由器管理界面检查。")
        if enabled and row.radio_disabled:
            raise SignalError("parent_disabled", _ERRORS["parent_disabled"])
        if enabled == (not row.disabled):
            raise SignalError("changed", _ERRORS["changed"])
        token = uuid4().hex
        backup = f"/etc/winbox-wireless-backups/{token}/wireless"
        try:
            self._run("change", cancel_event, revision=inventory.revision,
                      section=section, enabled=enabled, token=token)
            for attempt in range(6):
                current = self.read(cancel_event)
                actual = next((r for r in current.rows if r.section == section), None)
                expected = "active" if enabled else "inactive"
                if actual and actual.disabled == (not enabled) and actual.running == expected:
                    return current
                if attempt < 5:
                    if cancel_event is not None:
                        if cancel_event.wait(1):
                            raise SignalError("cancelled", "已请求停止核实。")
                    else:
                        time.sleep(1)
            raise SignalError("unconfirmed", "配置或运行状态未达到请求值。")
        except Exception as exc:
            # 仅传播本模块已脱敏的摘要；未知异常不得携带原始 stdout/stderr。
            # 错误码原样保留，服务层靠它判断是否缺依赖。
            code = exc.code if isinstance(exc, SignalError) else "internal"
            detail = str(exc) if isinstance(exc, RuntimeError) else "设备执行异常。"
            raise SignalError(
                code,
                f"路由器启停结果未确认：{detail} 请重连并刷新核对；不自动回滚。"
                f"若备份步骤已完成，原配置在路由器 {backup}；恢复前请由管理员核对后续改动。"
            ) from None

    def _run(self, action, cancel_event, **values):
        """统一有限时执行、取消和 JSON 校验；拒绝输出原始错误或配置内容。

        默认解释器缺依赖时探针找一次版本化替代并重试；库缺失则原样上报依赖错误。
        """
        try:
            return self._run_with_bin(action, self._lua_bin, cancel_event, **values)
        except SignalError as exc:
            if exc.code != "dependencies" or self._lua_bin != "lua":
                raise
            probe = self.probe_dependencies(cancel_event)
            alt = probe.get("lua_bin", "")
            if not alt or alt == "lua" or not all(probe[key] for key in ("uci", "ubus", "jsonc")):
                raise
            self._lua_bin = alt
            return self._run_with_bin(action, alt, cancel_event, **values)

    def _run_with_bin(self, action, lua_bin, cancel_event, **values):
        """用指定解释器执行 Lua 事务并校验信封；错误码原样透出。"""
        stdout = self._execute(
            "router_signal_" + action,
            signal_command(action, lua_bin, **values), 20, cancel_event,
        )
        try:
            data = json.loads(stdout)
            if not isinstance(data, dict):
                raise ValueError()
        except (ValueError, TypeError):
            raise SignalError("internal", "路由器响应不是完整 JSON；请检查固件依赖与连接后刷新。") from None
        if data.get("ok") is not True:
            code = data.get("code")
            raise SignalError(
                code if code in _ERRORS else "internal",
                "路由器 wireless：" + _ERRORS.get(code, _ERRORS["internal"]),
            )
        if not isinstance(data.get("result"), dict):
            raise SignalError("internal", "路由器响应缺少核实结果；请刷新后重试。")
        return data["result"]

    def _execute(self, command_name, command, timeout, cancel_event):
        """执行单条命令并返回 stdout；取消/超时/非零退出一律转脱敏错误。"""
        if cancel_event is not None and cancel_event.is_set():
            raise SignalError("cancelled", "信号管理已取消；请刷新核对设备状态。")
        try:
            result = self.runner.run(
                command_name, command, timeout=timeout, cancel_event=cancel_event,
            )
        except Exception:
            raise SignalError("transport", "路由器远程连接异常；请重新登录后刷新核对。") from None
        if result.cancelled or result.timed_out or result.exit_code != 0:
            raise SignalError(
                "transport",
                "路由器命令被取消、超时或无权限执行；状态未确认，请检查连接和权限后刷新。",
            )
        if len(result.stdout) > 512 * 1024:
            raise SignalError("internal", "路由器响应不是完整 JSON；请检查固件依赖与连接后刷新。")
        return result.stdout
