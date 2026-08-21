"""Windows LocalGPO 防火墙规则服务。

主要作用：通过 IGroupPolicyObject 修改本地组策略源 Registry.pol，使规则能够在
gpedit.msc 中显示，并在 gpupdate 后验证规则已进入 ActiveStore。

调用约定：普通进程使用 run_elevated_request()；隐藏的管理员进程使用
run_request_file()。本模块不依赖 Qt，也不创建任何界面控件。
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
import winreg
from contextlib import contextmanager
from pathlib import Path

from modules.platform_services.windows_uac import run_elevated


LOCAL_GPO_FIREWALL_ARG = "--local-gpo-firewall"
FIREWALL_SUBKEY = r"Software\Policies\Microsoft\WindowsFirewall\FirewallRules"
STARTUP_OWNER = "startup"
OWNER_DESCRIPTION_PREFIX = "Managed by WinBox; owner="
_GPO_OPEN_LOAD_REGISTRY = 1
_GPO_SECTION_MACHINE = 2
_CLSCTX_INPROC_SERVER = 1
_COINIT_APARTMENTTHREADED = 2
_WAIT_OBJECT_0 = 0
_WAIT_ABANDONED = 128
_WAIT_TIMEOUT = 258


class GUID(ctypes.Structure):
    """ctypes 使用的 Windows GUID 结构。"""

    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_text(cls, value: str):
        """把标准 GUID 文本转换为 Windows 内存布局。"""

        raw = uuid.UUID(value).bytes_le
        return cls.from_buffer_copy(raw)


CLSID_GROUP_POLICY_OBJECT = GUID.from_text("EA502722-A23D-11D1-A7D3-0000F87571E3")
IID_GROUP_POLICY_OBJECT = GUID.from_text("EA502723-A23D-11D1-A7D3-0000F87571E3")
IID_IUNKNOWN = GUID.from_text("00000000-0000-0000-C000-000000000046")
REGISTRY_EXTENSION_GUID = GUID.from_text("35378EAC-683F-11D2-A89A-00C04FBBCFA2")
REGISTRY_SNAPIN_GUID = GUID.from_text("0F6B957D-509E-11D1-A7CC-0000F87571E3")


def _check_hresult(result: int, action: str) -> None:
    """HRESULT 失败时抛出包含动作和错误码的异常。"""

    if result < 0:
        raise OSError(f"{action} 失败：HRESULT 0x{result & 0xFFFFFFFF:08X}")


class LocalGroupPolicy:
    """打开本机计算机策略，并提供防火墙值的读取、写入和保存。

    副作用：构造时初始化 COM 并打开 Local Machine GPO；close() 释放注册表句柄和
    COM 对象。写入只有调用 save() 后才会落入 Registry.pol。
    """

    def __init__(self, writable: bool = False):
        self._ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        self._ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._ole32.CoInitializeEx.restype = ctypes.c_long
        self._ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(GUID),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self._ole32.CoCreateInstance.restype = ctypes.c_long
        self._ole32.CoUninitialize.argtypes = []
        self._ole32.CoUninitialize.restype = None
        self._initialized = False
        self._object = ctypes.c_void_p()
        self._key = None
        result = self._ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        if result in (0, 1):
            self._initialized = True
        elif result & 0xFFFFFFFF != 0x80010106:  # RPC_E_CHANGED_MODE
            _check_hresult(result, "CoInitializeEx")
        unknown = ctypes.c_void_p()
        result = self._ole32.CoCreateInstance(
            ctypes.byref(CLSID_GROUP_POLICY_OBJECT),
            None,
            _CLSCTX_INPROC_SERVER,
            ctypes.byref(IID_IUNKNOWN),
            ctypes.byref(unknown),
        )
        _check_hresult(result, "CoCreateInstance(IUnknown)")
        try:
            vtable = ctypes.cast(unknown, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            query_interface = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(GUID),
                ctypes.POINTER(ctypes.c_void_p),
            )(vtable[0])
            result = query_interface(unknown, ctypes.byref(IID_GROUP_POLICY_OBJECT), ctypes.byref(self._object))
            _check_hresult(result, "QueryInterface(IGroupPolicyObject)")
        finally:
            vtable = ctypes.cast(unknown, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])(unknown)
        self._call(5, ctypes.c_long, [ctypes.c_uint32], _GPO_OPEN_LOAD_REGISTRY, action="OpenLocalMachineGPO")
        handle = ctypes.wintypes.HKEY()
        self._call(
            15,
            ctypes.c_long,
            [ctypes.c_uint32, ctypes.POINTER(ctypes.wintypes.HKEY)],
            _GPO_SECTION_MACHINE,
            ctypes.byref(handle),
            action="GetRegistryKey",
        )
        access = winreg.KEY_READ | (winreg.KEY_WRITE if writable else 0)
        try:
            if writable:
                self._key = winreg.CreateKeyEx(handle.value, FIREWALL_SUBKEY, 0, access)
            else:
                self._key = winreg.OpenKey(handle.value, FIREWALL_SUBKEY, 0, access)
        except FileNotFoundError:
            if writable:
                raise
            self._key = None

    def _call(self, index, restype, argtypes, *args, action):
        vtable = ctypes.cast(self._object, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        method = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])
        result = method(self._object, *args)
        if restype is ctypes.c_long:
            _check_hresult(result, action)
        return result

    def values(self) -> list[tuple[str, str]]:
        """返回 FirewallRules 下全部字符串值。"""

        if self._key is None:
            return []
        values = []
        index = 0
        while True:
            try:
                name, value, _kind = winreg.EnumValue(self._key, index)
            except OSError:
                break
            index += 1
            if isinstance(value, str):
                values.append((name, value))
        return values

    def replace(self, delete_names: list[str], additions: list[tuple[str, str]]) -> None:
        """删除指定值并添加新 GUID 值；调用者随后必须 save()。"""

        if self._key is None:
            raise OSError("LocalGPO 防火墙策略键不可写")
        for name in delete_names:
            try:
                winreg.DeleteValue(self._key, name)
            except FileNotFoundError:
                continue
        for name, value in additions:
            winreg.SetValueEx(self._key, name, 0, winreg.REG_SZ, value)

    def save(self) -> None:
        """调用 IGroupPolicyObject.Save()，把策略视图写入 Registry.pol。"""

        self._call(
            7,
            ctypes.c_long,
            [ctypes.wintypes.BOOL, ctypes.wintypes.BOOL, ctypes.POINTER(GUID), ctypes.POINTER(GUID)],
            True,
            True,
            ctypes.byref(REGISTRY_EXTENSION_GUID),
            ctypes.byref(REGISTRY_SNAPIN_GUID),
            action="IGroupPolicyObject.Save",
        )

    def close(self) -> None:
        """释放注册表句柄、COM 对象和当前线程的 COM 初始化。"""

        if self._key is not None:
            self._key.Close()
            self._key = None
        if self._object:
            try:
                self._call(2, ctypes.c_ulong, [], action="IUnknown.Release")
            finally:
                self._object = ctypes.c_void_p()
        if self._initialized:
            self._ole32.CoUninitialize()
            self._initialized = False

    def __enter__(self):
        return self

    def __exit__(self, _type, _value, _traceback):
        self.close()


@contextmanager
def _policy_mutex(timeout_ms: int = 120000):
    """串行化 WinBox LocalGPO 修改，防止并发更新丢失其他规则。"""

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.wintypes.BOOL, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = ctypes.wintypes.DWORD
    kernel32.ReleaseMutex.argtypes = [ctypes.wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
    handle = kernel32.CreateMutexW(None, False, "Global\\WinBoxLocalGpoFirewall")
    if not handle:
        raise OSError(f"创建 LocalGPO 互斥锁失败：{ctypes.get_last_error()}")
    wait_result = kernel32.WaitForSingleObject(handle, timeout_ms)
    if wait_result == _WAIT_TIMEOUT:
        kernel32.CloseHandle(handle)
        raise TimeoutError("等待其他 WinBox 防火墙操作超时")
    if wait_result not in {_WAIT_OBJECT_0, _WAIT_ABANDONED}:
        kernel32.CloseHandle(handle)
        raise OSError(f"等待 LocalGPO 互斥锁失败：{wait_result}")
    try:
        yield
    finally:
        kernel32.ReleaseMutex(handle)
        kernel32.CloseHandle(handle)


def _fields(value: str) -> dict[str, str]:
    """解析 Windows 防火墙 v2.30 规则字段。"""

    result = {}
    for part in str(value).split("|"):
        if "=" in part:
            key, field_value = part.split("=", 1)
            if key:
                result[key] = field_value
    return result


def _owner_description(owner: str) -> str:
    return OWNER_DESCRIPTION_PREFIX + owner


def _rule_value(program: Path, display_name: str, owner: str) -> str:
    return (
        "v2.30|Action=Allow|Active=TRUE|Dir=Out|"
        f"App={program}|Name={display_name}|Desc={_owner_description(owner)}|"
    )


def startup_rule_name(program: Path) -> str:
    """生成 WinBox 启动联网组件的稳定规则名。"""

    import hashlib

    digest = hashlib.sha1(str(program).casefold().encode("utf-8", errors="ignore")).hexdigest()[:10]
    return f"WinBox Startup - {digest} - {program.name}"


def _normalize_request(request: dict) -> tuple[str, list[dict]]:
    """校验请求并返回所有权和规范化规则列表。"""

    owner = str(request.get("owner", "")).strip()
    if not owner or "|" in owner:
        raise ValueError("防火墙规则 owner 无效")
    operation = str(request.get("operation", "ensure"))
    rules = []
    for raw in request.get("rules", []):
        program = Path(str(raw.get("program", ""))).resolve()
        if operation != "remove" and (not program.is_file() or program.suffix.lower() != ".exe"):
            raise FileNotFoundError(f"防火墙程序不存在或不是 EXE：{program}")
        display_name = str(raw.get("name", "")).strip()
        if not display_name or "|" in display_name:
            raise ValueError(f"防火墙规则名称无效：{display_name}")
        rules.append({"program": program, "name": display_name})
    if operation != "remove" and not rules:
        raise ValueError("没有需要处理的防火墙程序")
    return owner, rules


def _source_matches(owner: str) -> list[dict]:
    """从 LocalGPO 源读取当前 owner 的规则。"""

    marker = _owner_description(owner)
    policy_path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "GroupPolicy" / "Machine" / "Registry.pol"
    try:
        text = policy_path.read_bytes().decode("utf-16le", errors="ignore")
    except OSError:
        return []
    matches = []
    for index, match in enumerate(re.finditer(r"v2\.30\|[^\x00\]]+\|", text)):
        fields = _fields(match.group(0))
        if fields.get("Desc") == marker:
            matches.append({"value_name": f"source-{index}", "fields": fields})
    return matches


def check_rules(request: dict) -> dict:
    """普通权限检查 owner 的 LocalGPO 规则集是否与请求完全一致。"""

    owner, rules = _normalize_request(request)
    source = _source_matches(owner)
    expected = {(rule["name"].casefold(), str(rule["program"]).casefold()) for rule in rules}
    actual = {
        (entry["fields"].get("Name", "").casefold(), entry["fields"].get("App", "").casefold())
        for entry in source
        if entry["fields"].get("Action") == "Allow"
        and entry["fields"].get("Active") == "TRUE"
        and entry["fields"].get("Dir") == "Out"
    }
    return {
        "success": expected == actual,
        "count": len(actual),
        "missing": sorted(expected - actual),
        "extra": sorted(actual - expected),
    }


def _powershell_json(script: str, timeout: int = 45):
    """运行 PowerShell 并解析其 UTF-8 Base64 JSON 输出。

    Windows PowerShell 5 的控制台代码页会破坏中文路径，因此脚本必须只向 stdout
    输出 ASCII Base64；解码后再按 UTF-8 解析 JSON。
    """

    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise OSError((result.stderr or result.stdout or f"PowerShell 退出码 {result.returncode}").strip())
    text = result.stdout.strip()
    if not text:
        return []
    return json.loads(base64.b64decode(text).decode("utf-8"))


def _active_rules(display_names: list[str]) -> list[dict]:
    """管理员权限查询 ActiveStore 中指定名称的规则及程序路径。"""

    names_json = json.dumps(display_names, ensure_ascii=False)
    script = f"""
$ErrorActionPreference = 'Stop'
$names = ConvertFrom-Json @'
{names_json}
'@
$rows = @()
foreach ($name in $names) {{
    Get-NetFirewallRule -PolicyStore ActiveStore -DisplayName $name -ErrorAction SilentlyContinue |
        Where-Object {{ $_.Direction -eq 'Outbound' -and $_.Action -eq 'Allow' -and $_.Enabled -eq 'True' }} |
        ForEach-Object {{
            $rule = $_
            $rule | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue | ForEach-Object {{
                $rows += [pscustomobject]@{{ name = $rule.DisplayName; program = $_.Program; description = $rule.Description }}
            }}
        }}
}}
$json = if ($rows.Count -eq 0) {{ '[]' }} else {{ $rows | ConvertTo-Json -Compress }}
[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes([string]$json))
"""
    data = _powershell_json(script)
    if isinstance(data, dict):
        return [data]
    return data or []


def _verify_active(rules: list[dict], owner: str, *, absent: bool = False) -> None:
    expected = {(rule["name"].casefold(), str(rule["program"]).casefold()) for rule in rules}
    marker = _owner_description(owner).casefold()
    for _attempt in range(5):
        active = _active_rules([rule["name"] for rule in rules])
        actual = {
            (str(row.get("name", "")).casefold(), str(row.get("program", "")).casefold())
            for row in active
            if str(row.get("description", "")).casefold() == marker
        }
        if (absent and not (expected & actual)) or (not absent and expected.issubset(actual)):
            return
        time.sleep(1)
    action = "删除" if absent else "创建"
    raise OSError(f"LocalGPO 规则已保存，但 ActiveStore {action}验证失败")


def _cleanup_legacy_local_rules(rules: list[dict]) -> None:
    """迁移时删除同路径的旧 WinBox 本地持久规则，不触碰用户规则。"""

    paths_json = json.dumps([str(rule["program"]) for rule in rules], ensure_ascii=False)
    script = f"""
$ErrorActionPreference = 'Stop'
$paths = ConvertFrom-Json @'
{paths_json}
'@
Get-NetFirewallRule -Group 'WinBox Temporary Network Access' -ErrorAction SilentlyContinue |
    ForEach-Object {{
        $rule = $_
        $app = $rule | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue
        if ($app.Program -and ($paths -icontains $app.Program)) {{ $rule | Remove-NetFirewallRule -ErrorAction Stop }}
    }}
[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes('[]'))
"""
    _powershell_json(script)


def _cleanup_legacy_policy_results(rules: list[dict]) -> None:
    """删除旧版直接写入 Policies 运行键、但不属于 Registry.pol 的同路径规则。"""

    paths = {str(rule["program"]).casefold() for rule in rules}
    key_path = r"SOFTWARE\Policies\Microsoft\WindowsFirewall\FirewallRules"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            delete_names = []
            index = 0
            while True:
                try:
                    value_name, value, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                fields = _fields(str(value))
                if fields.get("Name", "").startswith("WinBox Allow - ") and fields.get("App", "").casefold() in paths:
                    delete_names.append(value_name)
            for value_name in delete_names:
                winreg.DeleteValue(key, value_name)
    except FileNotFoundError:
        return


def apply_request(request: dict) -> dict:
    """管理员权限创建或删除当前 owner 的 LocalGPO 规则并验证运行态。"""

    owner, rules = _normalize_request(request)
    operation = str(request.get("operation", "ensure"))
    if operation not in {"ensure", "remove"}:
        raise ValueError(f"不支持的 LocalGPO 操作：{operation}")
    marker = _owner_description(owner)
    with _policy_mutex():
        with LocalGroupPolicy(writable=True) as policy:
            values = policy.values()
            delete_names = []
            removed_rules = []
            for value_name, value in values:
                fields = _fields(value)
                owned = fields.get("Desc") == marker
                legacy = (
                    fields.get("Name", "").startswith("WinBox Allow - ")
                    and any(fields.get("App", "").casefold() == str(rule["program"]).casefold() for rule in rules)
                )
                if owned or legacy:
                    delete_names.append(value_name)
                if owned and fields.get("Name") and fields.get("App"):
                    removed_rules.append({"name": fields["Name"], "program": Path(fields["App"])})
            additions = []
            if operation == "ensure":
                additions = [
                    ("{" + str(uuid.uuid4()).upper() + "}", _rule_value(rule["program"], rule["name"], owner))
                    for rule in rules
                ]
            policy.replace(delete_names, additions)
            policy.save()
        if rules:
            # 旧版本曾直接写 Policies 运行键；先删除同路径旧值，再让 gpupdate 从
            # Registry.pol 应用新规则，避免新旧规则在 ActiveStore 中同时存在。
            _cleanup_legacy_policy_results(rules)
        gpupdate = subprocess.run(
            ["gpupdate.exe", "/target:computer", "/force"],
            capture_output=True,
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if gpupdate.returncode != 0:
            raise OSError(f"gpupdate 失败，退出码：{gpupdate.returncode}")
        if rules:
            _cleanup_legacy_local_rules(rules)
        if operation == "ensure":
            _verify_active(rules, owner)
        elif removed_rules:
            _verify_active(removed_rules, owner, absent=True)
    count = len(rules) if operation == "ensure" else len(removed_rules)
    return {"success": True, "operation": operation, "owner": owner, "count": count}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_request_file(argv: list[str]) -> int:
    """隐藏管理员入口：读取请求 JSON，执行操作并写结果 JSON。"""

    try:
        index = argv.index(LOCAL_GPO_FIREWALL_ARG)
        request_path = Path(argv[index + 1])
        result_path = Path(argv[index + 2])
        request = json.loads(request_path.read_text(encoding="utf-8-sig"))
        if request.get("operation") == "self_test":
            _write_json(result_path, {"success": True, "self_test": True, "backend": "python-localgpo"})
            return 0
        result = apply_request(request)
        _write_json(result_path, result)
        return 0
    except Exception as exc:
        try:
            result_path = Path(argv[argv.index(LOCAL_GPO_FIREWALL_ARG) + 2])
            _write_json(result_path, {"success": False, "error": str(exc)})
        except Exception:
            pass
        return 1


def run_elevated_request(request: dict, timeout_ms: int = 600000) -> dict:
    """普通进程通过 UAC 启动隐藏 WinBox/Python 入口并返回结构化结果。"""

    temp_root = Path(tempfile.mkdtemp(prefix="winbox-localgpo-"))
    request_path = temp_root / "request.json"
    result_path = temp_root / "result.json"
    _write_json(request_path, request)
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable)
        arguments = subprocess.list2cmdline([LOCAL_GPO_FIREWALL_ARG, str(request_path), str(result_path)])
        workdir = executable.parent
    else:
        executable = Path(sys.executable)
        main_path = Path(__file__).resolve().parents[2] / "main.py"
        arguments = subprocess.list2cmdline([str(main_path), LOCAL_GPO_FIREWALL_ARG, str(request_path), str(result_path)])
        workdir = main_path.parent
    try:
        launched, exit_code = run_elevated(
            executable,
            arguments,
            timeout_ms=timeout_ms,
            show_window=False,
            working_directory=workdir,
        )
        if not launched:
            reason = "用户取消 UAC" if exit_code == 1223 else f"无法启动管理员进程（错误码 {exit_code}）"
            return {"success": False, "error": reason}
        if not result_path.is_file():
            return {"success": False, "error": f"管理员防火墙进程未写结果（退出码 {exit_code}）"}
        result = json.loads(result_path.read_text(encoding="utf-8"))
        if exit_code != 0 and result.get("success"):
            return {"success": False, "error": f"管理员防火墙进程退出码 {exit_code}"}
        return result
    except Exception as exc:
        return {"success": False, "error": f"LocalGPO 防火墙操作异常：{exc}"}
    finally:
        for path in (request_path, result_path):
            path.unlink(missing_ok=True)
        try:
            temp_root.rmdir()
        except OSError:
            pass
