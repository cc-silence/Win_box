"""用户脚本执行器。

主要作用：同步或异步执行下载链接脚本，解析脚本输出中的 JSON，并按 WinBox
代理策略使用直连或代理通道。

输入参数：脚本路径、脚本类型、超时时间、可选架构参数和下载模式。

返回值：同步接口返回 JSON 字典或 None；异步接口通过 Qt signal 返回结果。

副作用：会启动外部进程；BAT 勾选 PowerShell 联网时会临时修改防火墙规则。
"""

import os
import json
import subprocess
import time
import uuid
from modules.network_diagnostics import capture_attempt, record_event, probe_failed_proxy
from dataclasses import replace
from pathlib import Path

from modules.http_socks_bridge import ProxyBridgePool
from modules.network_messages import attempt_message, describe_channel
from modules.version_services.download_size import enrich_download_sizes
from threading import Thread

from PySide6.QtCore import QObject, Signal

from modules.network_policy import (
    allowed_channels,
    blocked_proxy_message,
    env_for_channel,
)
from modules.platform_services.windows_firewall import (
    ensure_temporary_allow_rules,
    remove_temporary_rules,
)
from modules.version_services.powershell_network import (
    bat_needs_powershell_network as _bat_needs_powershell_network,
    find_system_powershell as _find_system_powershell,
)
from modules.version_services.script_environment import (
    build_winbox_proxy_env,
    detect_system_proxy,
    format_diagnostic_error,
    display_script_error,
    inject_winbox_curl_env,
)
from modules.version_services.script_output import (
    invalid_json_message,
    parse_script_output,
)
from scripts.python_script_host import build_python_script_command
from modules.platform_services.runtime import background_script_command, background_script_options


class ScriptRunner(QObject):
    """执行用户脚本并解析 JSON 输出。

    主要作用：负责同步或异步执行下载链接脚本，并把脚本 stdout 中的 JSON
    转成字典后通过返回值或 Qt 信号交给版本检测流程。

    输入参数：脚本路径、脚本类型和可选超时时间。
    返回值：同步接口返回 JSON 字典或 None；异步接口通过信号返回结果。
    副作用：会启动外部进程；打包后 Python 脚本会通过 WinBox.exe 的隐藏
    脚本宿主模式运行，不会打开新的主窗口。
    """

    scriptStarted = Signal(str)
    scriptFinished = Signal(str, dict)
    scriptFailed = Signal(str, str)
    scriptOutput = Signal(str, str)
    networkProgress = Signal(str, str, str)  # context_id, message, level

    def __init__(self, parent=None, config_manager=None):
        """初始化脚本执行器。

        参数：config_manager 用于读取代理策略；parent 是 Qt 父对象。
        副作用：只初始化内部状态，不启动任何进程。
        """

        super().__init__(parent)
        self._config_manager = config_manager
        # 用于 BAT PowerShell 联网临时防火墙规则的一次性添加/清理
        self._ps_allowed = False
        self._ps_fw_rules: list[str] = []
        self._ps_session_id = f"sr_{os.getpid()}"

    def _ensure_powershell_network(self):
        """确保系统 powershell.exe 已临时放行出站。

        只在当前实例未放行过时触发 UAC 添加规则，后续调用直接跳过。
        返回值：True 表示已确保放行；False 表示无法放行（未找到 powershell.exe / UAC 取消）。
        副作用：可能触发 UAC；会修改 Windows 防火墙规则。
        """

        if self._ps_allowed:
            return True
        ps_path = _find_system_powershell()
        if not ps_path:
            return False
        created, _messages = ensure_temporary_allow_rules([ps_path], self._ps_session_id)
        self._ps_fw_rules = created
        self._ps_allowed = True
        return True

    def _cleanup_powershell_network(self):
        """清理本次实例添加的 PowerShell 临时防火墙规则。"""

        if self._ps_fw_rules:
            remove_temporary_rules(self._ps_fw_rules)
            self._ps_fw_rules.clear()
        self._ps_allowed = False

    @property
    def powershell_firewall_rule_names(self) -> list[str]:
        """返回本次实例添加的 PowerShell 防火墙规则名列表，供 main.py 统一清理。"""
        return list(self._ps_fw_rules)

    @staticmethod
    def _inject_winbox_curl_env(env):
        """向环境变量字典中注入 WINBOX_CURL。"""
        return inject_winbox_curl_env(env)

    def _build_winbox_proxy_env(self):
        """按 WinBox 代理设置构造脚本进程环境；保留给旧调用兜底使用。"""
        return build_winbox_proxy_env(self._config_manager)

    def _run_script_process(self, path, script_type, timeout_ms, env=None, arch=None):
        """执行脚本进程。

        env 为 None 时继承系统环境，表示优先使用当前系统网络；传入字典时使用指定代理环境。
        arch 为 None 时不传架构参数给脚本（向后兼容）；传入 "x64" 或 "x86" 时作为脚本参数。
        返回值是 (success, output)，不会直接修改界面状态。
        """

        if script_type == "python":
            return self._run_python(path, timeout_ms, env=env, arch=arch)
        if script_type == "bat":
            return self._run_bat(path, timeout_ms, env=env, arch=arch)
        return False, "不支持的脚本类型"

    def _run_with_system_then_proxy(self, path, script_type, timeout_ms, arch=None, download_mode="direct", context_id=""):
        """按当前代理开关和软件下载方式执行脚本。

        规则由 WinBox 下载方式决定：direct 只试清代理直连；proxy 只试代理
        通道。直连失败后是否改用代理由界面上的用户操作决定，脚本只继承当前
        通道环境，不得自行切换代理或直连。
        """

        if self._config_manager is None:
            channels = []
        else:
            channels = allowed_channels(self._config_manager, download_mode)
        if not channels:
            return False, blocked_proxy_message("这个软件")

        diagnostic = {
            "system_proxy": self._detect_system_proxy(),
            "routes": [],
        }
        last_output = ""
        for index, channel in enumerate(channels):
            self.networkProgress.emit(context_id, attempt_message("检测", channel), "info")
            attempt_id = uuid.uuid4().hex[:12]
            started = time.monotonic()
            capture_attempt(channel, Path(path).name, attempt_id)
            try:
                with ProxyBridgePool(context_id=attempt_id) as bridges:
                    direct_endpoint = bridges.direct_proxy() if channel.name == 'direct' else ''
                    effective = replace(channel, proxy_url=bridges.http_proxy(channel.proxy_url))
                    channel_env = env_for_channel(effective, direct_endpoint=direct_endpoint)
                    success, output = self._run_script_process(
                        path, script_type, timeout_ms, env=channel_env, arch=arch,
                    )
                    if self._script_run_succeeded(success, output):
                        payload = self._parse_output(output)
                        if isinstance(payload, dict) and payload.get('success'):
                            enriched = enrich_download_sizes(payload, self._inject_winbox_curl_env(channel_env))
                            if enriched != payload:
                                output = json.dumps(enriched, ensure_ascii=False)

            except (OSError, ValueError, RuntimeError) as error:
                success, output = False, f"{channel.label}连接失败：{error}"
            passed = self._script_run_succeeded(success, output)
            record_event("attempt_result", attempt_id=attempt_id, script=Path(path).name,
                         channel=channel.name, success=passed,
                         elapsed_ms=round((time.monotonic()-started)*1000))
            if not passed and channel.proxy_url:
                probe_failed_proxy(channel.proxy_url, attempt_id)
            diagnostic["routes"].append((channel.label, channel.proxy_url, output))
            last_output = output
            if passed:
                return success, output

            if index + 1 < len(channels):
                reason = display_script_error(output).replace("\n", " ")[:200]
                message = (f"{describe_channel(channel)}检测失败：{reason}；"
                           f"接下来尝试{describe_channel(channels[index + 1])}。")
                self.networkProgress.emit(context_id, message, "warning")

        return False, self._format_diagnostic_error(last_output, diagnostic)

    def _detect_system_proxy(self):
        """检测系统环境变量中的代理设置，返回可读描述。"""
        return detect_system_proxy()

    def _format_diagnostic_error(self, original_error, diagnostic):
        """生成带诊断信息的错误消息，方便用户直接截图反馈。"""
        return format_diagnostic_error(original_error, diagnostic)

    def _script_run_succeeded(self, process_success, output):
        """判断脚本是否真的检测成功。

        参数：process_success 只表示进程层面可执行且可能输出了 JSON；output 是脚本 stdout。
        返回值：True 表示脚本 JSON 没有明确返回 success=false。
        副作用：无。

        注意：内置脚本在网络失败时会输出合法 JSON：{"success": false, ...}。
        这种情况必须视为检测失败，交由界面显示手动重试选项。
        """

        if not process_success:
            return False
        result = self._parse_output(output)
        if isinstance(result, dict) and result.get("success") is False:
            return False
        return True

    def run_script(self, script_path, script_type=None, timeout_ms=30000, arch=None, download_mode="direct",
                   allow_powershell_network=False, context_id=""):
        """同步执行脚本并等待结果。

        arch：可选的架构参数（"x64" 或 "x86"），传给脚本作为架构选择。
        allow_powershell_network：仅 BAT 脚本有效。勾选后临时放行 powershell.exe 联网。
        """

        path = Path(script_path)
        if script_type is None:
            script_type = self._infer_type(path)
        if script_type not in ("python", "bat"):
            self.scriptFailed.emit(str(path), "不支持的脚本类型")
            return None
        # BAT 且允许 PowerShell 联网时，在检测前放行
        ps_wrapped = False
        if script_type == "bat" and allow_powershell_network and _bat_needs_powershell_network(path):
            self._ensure_powershell_network()
            ps_wrapped = True
        success, output = self._run_with_system_then_proxy(path, script_type, timeout_ms, arch=arch, download_mode=download_mode, context_id=context_id)
        # BAT 执行完清理 PowerShell 规则
        if ps_wrapped:
            self._cleanup_powershell_network()
        self.scriptOutput.emit(str(path), output)
        if not success:
            self.scriptFailed.emit(str(path), output or "脚本执行失败")
            return None
        result = self._parse_output(output)
        if result is None:
            self.scriptFailed.emit(str(path), self._invalid_json_message(output))
            return None
        self.scriptFinished.emit(str(path), result)
        return result

    def run_script_async(self, script_path, script_type=None, arch=None, download_mode="direct",
                         allow_powershell_network=False, context_id=""):
        """异步执行脚本，通过信号返回结果。

        arch：可选的架构参数（"x64" 或 "x86"），传给脚本作为架构选择。
        allow_powershell_network：仅 BAT 脚本有效。勾选后临时放行 powershell.exe 联网。
        """

        path = Path(script_path)
        if script_type is None:
            script_type = self._infer_type(path)
        if script_type == "python":
            thread = Thread(target=self._run_python_async_worker, args=(path, arch, download_mode, context_id), daemon=True)
            thread.start()
            return
        elif script_type == "bat":
            thread = Thread(target=self._run_bat_async_worker, args=(path, arch, download_mode, allow_powershell_network, context_id), daemon=True)
            thread.start()
            return
        else:
            self.scriptFailed.emit(str(path), "不支持的脚本类型")
            return

    def _run_python_async_worker(self, path, arch=None, download_mode="direct", context_id=""):
        """在线程中执行 Python 用户脚本并通过信号返回结果。

        参数：path 是要执行的 Python 脚本路径。
        arch：可选的架构参数，传给脚本的 --arch 参数。
        返回值：无；执行结果通过 scriptFinished/scriptFailed/scriptOutput 信号发送。
        副作用：会启动隐藏子进程；不会直接操作 UI 控件。
        """

        success, output = self._run_with_system_then_proxy(path, "python", 30000, arch=arch, download_mode=download_mode, context_id=context_id)
        self.scriptOutput.emit(str(path), output)
        if not success:
            self.scriptFailed.emit(str(path), output or "脚本执行失败")
            return
        result = self._parse_output(output)
        if result is None:
            self.scriptFailed.emit(str(path), self._invalid_json_message(output))
            return
        self.scriptFinished.emit(str(path), result)

    def _run_bat_async_worker(self, path, arch=None, download_mode="direct", allow_powershell_network=False, context_id=""):
        """在线程中执行 BAT 用户脚本，检测网络时同样按系统环境优先、WinBox 代理兜底。"""

        ps_wrapped = False
        if allow_powershell_network and _bat_needs_powershell_network(path):
            self._ensure_powershell_network()
            ps_wrapped = True
        success, output = self._run_with_system_then_proxy(path, "bat", 30000, arch=arch, download_mode=download_mode, context_id=context_id)
        if ps_wrapped:
            self._cleanup_powershell_network()
        self.scriptOutput.emit(str(path), output)
        if not success:
            self.scriptFailed.emit(str(path), output or "脚本执行失败")
            return
        result = self._parse_output(output)
        if result is None:
            self.scriptFailed.emit(str(path), self._invalid_json_message(output))
            return
        self.scriptFinished.emit(str(path), result)

    def _infer_type(self, path):
        """通过文件后缀推断脚本类型。"""

        suffix = path.suffix.lower()
        if suffix == ".py":
            return "python"
        if suffix in (".bat", ".cmd"):
            return "bat"
        return None

    def _format_crash_message(self, path, stderr):
        """将脚本崩溃的原始错误输出格式化为用户概览 + 开发者详情。

        普通用户看到第一行就知道大概原因，开发者在"--- 开发者详情 ---"下面查堆栈。
        """

        script_name = Path(path).name
        lines = [l for l in stderr.strip().splitlines() if l.strip()]
        # 最后一行通常是最关键的异常摘要，如 "http.client.RemoteDisconnected: ..."
        summary = lines[-1] if lines else "未知错误"
        return (
            f"脚本异常（{script_name}）：{summary}\n"
            f"\n"
            f"--- 开发者详情 ---\n"
            f"{stderr.strip()}"
        )

    def _run_python(self, path, timeout_ms, env=None, arch=None):
        """执行 Python 用户脚本并捕获输出。

        参数 path 是脚本路径，timeout_ms 是超时毫秒数，env 是本次网络通道环境，
        arch 是可选架构参数。返回值为 (是否成功, 标准输出或错误信息)。
        副作用：启动 Python 脚本子进程；执行前注入内置 curl 路径，不修改主进程环境。
        """

        # Python 与 BAT 脚本统一使用内置 curl，避免打包后依赖系统 curl。
        env = self._inject_winbox_curl_env(env)
        try:
            extra_args = ["--arch", arch] if arch else None
            result = subprocess.run(
                background_script_command(build_python_script_command(path, extra_args=extra_args)),
                capture_output=True, text=True,
                timeout=timeout_ms / 1000, encoding="utf-8", errors="replace",
                cwd=str(path.parent),
                env=env,
                **background_script_options(),
            )
            stdout = (result.stdout or "").strip()
            if result.returncode != 0:
                parsed = self._parse_output(stdout)
                if parsed is not None:
                    return True, stdout
                err = stdout or (result.stderr or "").strip()
                if not stdout and result.stderr:
                    err = self._format_crash_message(path, result.stderr)
                return False, err
            return True, stdout
        except subprocess.TimeoutExpired:
            return False, "脚本执行超时"
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)

    def _run_bat(self, path, timeout_ms, env=None, arch=None):
        """执行 BAT 用户脚本并捕获输出。"""

        env = self._inject_winbox_curl_env(env)
        try:
            cmd = ["cmd.exe", "/c", str(path)]
            if arch:
                cmd.append(arch)
            result = subprocess.run(
                cmd,
                capture_output=True, text=True,
                timeout=timeout_ms / 1000, encoding="utf-8", errors="replace",
                cwd=str(path.parent),
                env=env,
                **background_script_options(),
            )
            stdout = (result.stdout or "").strip()
            if result.returncode != 0:
                parsed = self._parse_output(stdout)
                if parsed is not None:
                    return True, stdout
                err = stdout or (result.stderr or "").strip()
                if not stdout and result.stderr:
                    err = self._format_crash_message(path, result.stderr)
                return False, err
            return True, stdout
        except subprocess.TimeoutExpired:
            return False, "脚本执行超时"
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)

    def _parse_output(self, output):
        """从脚本输出中提取 JSON 字典。"""

        return parse_script_output(output)

    def _invalid_json_message(self, output):
        """生成脚本输出不是 JSON 时的可排查提示。"""

        return invalid_json_message(output)
