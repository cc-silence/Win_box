"""WinBox 发布包构建脚本。

这个脚本把 PyInstaller 打包、目录后处理和基础验证固定下来，避免每次手工移动
资源目录或隐藏脚本宿主时出错。

调用方式：
    python scripts/build_release.py

主要作用：
- 保留增量 build/ 缓存，重新生成 dist/WinBox，支持 --clean。
- 调用 WinBox.spec 生成发布包。
- 把用户可编辑资源目录移到 WinBox.exe 同级。
- 把 WinBoxScriptHost.exe 隐藏到 resources，避免用户误点。
- 检查关键文件是否存在，并验证内置 Python 脚本能在无 Python 环境的宿主里运行。

维护约定：
- 后续新增需要随软件发布且允许用户编辑的目录，添加到 EDITABLE_RESOURCE_DIRS。
- 后续新增必须存在的外部工具、主题、配置文件，添加到 REQUIRED_PATHS。
- 后续新增内置检测脚本，添加到 SCRIPT_CHECKS，确保打包后脚本宿主能执行。
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
import zlib
from datetime import datetime
from pathlib import Path

if __package__:
    from .release_resources import is_hashcat_runtime_cache
else:
    from release_resources import is_hashcat_runtime_cache


APP_NAME = "WinBox"
ROOT_DIR = Path(__file__).resolve().parent.parent
# 直接 python scripts/build_release.py 启动时 sys.path 首位是 scripts 目录，
# 后续阶段 import modules 会失败；固定把工程根加入搜索路径，幂等可重复执行。
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
DIST_DIR = ROOT_DIR / "dist"
PACKAGE_DIR = DIST_DIR / APP_NAME
RESOURCES_DIR = PACKAGE_DIR / "resources"
SPEC_FILE = ROOT_DIR / "WinBox.spec"

# 用户可编辑资源目录：打包后必须从 resources 移到 WinBox.exe 同级。
EDITABLE_RESOURCE_DIRS = ["images", "config", "themes", "bin", "user_scripts"]

# 发布包必须存在的关键文件。新增强依赖资源时同步加到这里。
REQUIRED_PATHS = [
    PACKAGE_DIR / "WinBox.exe",
    RESOURCES_DIR / "WinBoxScriptHost.exe",
    RESOURCES_DIR / "icon.ico",
    PACKAGE_DIR / "config" / "settings.ini",
    PACKAGE_DIR / "config" / "download.ini",
    PACKAGE_DIR / "config" / "software_items.json",
    PACKAGE_DIR / "config" / "capture" / "openwrt_settings.json",
    PACKAGE_DIR / "config" / "capture" / "openwrt_state.json",
    PACKAGE_DIR / "config" / "capture" / "openwrt_ui.json",
    PACKAGE_DIR / "config" / "capture" / "crack_settings.json",
    PACKAGE_DIR / "config" / "capture" / "crack_state.json",
    PACKAGE_DIR / "config" / "capture" / "crack_ui.json",
    PACKAGE_DIR / "themes" / "dark.qss",
    PACKAGE_DIR / "themes" / "light.qss",
    PACKAGE_DIR / "themes" / "page_partials" / "packet_capture_dark.qss",
    PACKAGE_DIR / "themes" / "page_partials" / "packet_capture_light.qss",
    PACKAGE_DIR / "themes" / "settings_partials" / "settings_dark.qss",
    PACKAGE_DIR / "themes" / "settings_partials" / "settings_light.qss",
    PACKAGE_DIR / "bin" / "aria2" / "aria2c.exe",
    PACKAGE_DIR / "bin" / "curl" / "curl.exe",
    PACKAGE_DIR / "bin" / "7zip" / "7z.exe",
    PACKAGE_DIR / "bin" / "7zip" / "7z.dll",
    PACKAGE_DIR / "bin" / "hashcat" / "hashcat.exe",
    PACKAGE_DIR / "bin" / "hashcat" / "hashcat.hcstat2",
    PACKAGE_DIR / "bin" / "hashcat" / "modules" / "module_00000.dll",
    PACKAGE_DIR / "bin" / "hashcat" / "modules" / "module_02500.dll",
    PACKAGE_DIR / "bin" / "hashcat" / "modules" / "module_22000.dll",
    PACKAGE_DIR / "bin" / "hashcat" / "OpenCL" / "m02500-pure.cl",
    PACKAGE_DIR / "bin" / "hashcat" / "OpenCL" / "m22000-pure.cl",
    PACKAGE_DIR / "bin" / "hashcat" / "docs" / "license.txt",
    PACKAGE_DIR / "bin" / "hashcat" / "docs" / "license_libs",
    PACKAGE_DIR / "user_scripts" / "update" / "VMware_17_zh_CN_补丁包.7z",
]

# 防火墙 LocalGPO 已内置为 Python 平台模块；发布包不得再依赖外置 PowerShell helper。
FORBIDDEN_LEGACY_PATHS = [
    PACKAGE_DIR / "bin" / "WinBoxGPO防火墙.ps1",
]

# 不必要的 Qt6 DLL（QML/Quick/虚拟键盘，纯 Widgets 应用不需要）
REMOVE_QT6_DLLS = [
    "Qt6Quick.dll",
    "Qt6Qml.dll",
    "Qt6QmlModels.dll",
    "Qt6VirtualKeyboard.dll",
]

# 内置示例脚本验证：这些脚本必须能通过隐藏宿主输出可解析 JSON。
SCRIPT_CHECKS = [
    PACKAGE_DIR / "user_scripts" / "download_link" / "python" / "下载_7zip.py",
    PACKAGE_DIR / "user_scripts" / "download_link" / "python" / "下载_v2rayN.py",
]

# 更新脚本不能在构建机上真正执行安装，因此通过无副作用的自检参数验证：
# 脚本文件已发布、WinBoxScriptHost 依赖完整、脚本入口可正常运行。
UPDATE_SCRIPT_CHECKS = [
    PACKAGE_DIR / "user_scripts" / "update" / "安装Windows补丁.py",
]

BAT_SCRIPT_CHECKS = [
    PACKAGE_DIR / "user_scripts" / "download_link" / "bat" / "下载Windows更新.bat",
    PACKAGE_DIR / "user_scripts" / "update" / "FDM_更新.bat",
    PACKAGE_DIR / "user_scripts" / "update" / "火狐浏览器_ESR_自定义更新.bat",
    PACKAGE_DIR / "user_scripts" / "update" / "Tor内核_更新.bat",
    PACKAGE_DIR / "user_scripts" / "update" / "Tor浏览器_更新.bat",
]


class BuildError(RuntimeError):
    """发布包构建失败。

    主要作用：让脚本在清理、打包、后处理或验证失败时统一抛出清晰错误。
    输入参数：错误消息字符串。
    返回值：无。
    副作用：无，只作为异常类型区分构建错误。
    """


def log(message: str) -> None:
    """输出构建进度。

    参数：message 是要显示的短文本。
    返回值：无。
    副作用：向 stdout 打印日志。
    """

    print(f"[{datetime.now():%H:%M:%S}] [build] {message}", flush=True)


def remove_path(path: Path) -> None:
    """删除旧构建产物。

    参数：path 是文件或目录路径。
    返回值：无。
    副作用：会删除指定路径。只用于 build/ 和 dist/WinBox 这类可重新生成目录。
    """

    if not path.exists():
        return
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    except PermissionError as exc:
        raise BuildError(
            f"无法删除旧产物：{path}\n"
            "通常是 WinBox.exe、WinBoxScriptHost.exe 或 aria2c.exe 还在运行。"
        ) from exc


def clean_old_outputs() -> None:
    """清理旧的打包输出。

    返回值：无。
    副作用：删除 dist/WinBox，保留构建缓存和宿主产物供 PyInstaller 校验复用。
    这样可以避免旧进程或旧文件混入新发布包。
    """

    import psutil

    package_root = str(PACKAGE_DIR.resolve()).casefold() + "\\"
    for process in psutil.process_iter(["pid", "exe"]):
        executable = process.info["exe"]
        if executable and executable.casefold().startswith(package_root):
            raise BuildError(f"Release is in use by PID {process.pid}: {executable}. Close it before packaging.")
    log("clean old build outputs")
    remove_path(PACKAGE_DIR)


def move_directory(src: Path, dst: Path) -> None:
    """移动目录，目标已存在时先删除。

    参数：src 是源目录；dst 是目标目录。
    返回值：无。
    副作用：同盘重命名目录，用于把资源从 resources 移到 exe 同级。
    """

    if not src.is_dir():
        raise BuildError(f"缺少资源目录：{src}")
    if dst.exists():
        shutil.rmtree(dst)
    src.rename(dst)


def postprocess_package() -> None:
    """整理 PyInstaller 初始产物为 WinBox 发布结构。

    返回值：无。
    副作用：移动资源目录和 WinBoxScriptHost.exe；icon.ico 保留在 resources，避免发布包根目录杂乱。
    """

    if not PACKAGE_DIR.is_dir():
        raise BuildError(f"缺少发布目录：{PACKAGE_DIR}")
    if not RESOURCES_DIR.is_dir():
        raise BuildError(f"缺少资源目录：{RESOURCES_DIR}")

    log("move editable resource directories to package root")
    for dirname in EDITABLE_RESOURCE_DIRS:
        move_directory(RESOURCES_DIR / dirname, PACKAGE_DIR / dirname)

    # COLLECT 副本移入 resources；原始宿主在 build/release-output 中供缓存复用。
    host_src = PACKAGE_DIR / "WinBoxScriptHost.exe"
    host_dst = RESOURCES_DIR / "WinBoxScriptHost.exe"
    if not host_src.is_file():
        raise BuildError("缺少 WinBoxScriptHost.exe，无法执行 Python 用户脚本。")
    host_src.replace(host_dst)


def make_package_paths_portable() -> None:
    """把发布配置中的项目内绝对路径转换为 ``{APP_DIR}``。

    返回值：无。
    副作用：会重写发布包 config 目录中的 JSON 配置，不修改源码配置。

    软件配置可能来自开发过程中的旧数据，其中脚本和图标仍指向构建机绝对路径。
    发布包换电脑后这些路径必然失效，因此构建阶段统一递归处理 JSON 字符串；
    只转换 ROOT_DIR 内的路径，用户自行配置的外部安装目录保持不变。
    """

    root_backslash = str(ROOT_DIR)
    root_slash = ROOT_DIR.as_posix()
    converted = 0

    def convert(value):
        nonlocal converted
        if isinstance(value, dict):
            return {key: convert(item) for key, item in value.items()}
        if isinstance(value, list):
            return [convert(item) for item in value]
        if not isinstance(value, str):
            return value
        normalized = value
        if normalized.casefold().startswith(root_backslash.casefold()):
            normalized = "{APP_DIR}" + normalized[len(root_backslash):]
        elif normalized.casefold().startswith(root_slash.casefold()):
            normalized = "{APP_DIR}" + normalized[len(root_slash):]
        if normalized != value:
            converted += 1
        return normalized

    config_paths = sorted((PACKAGE_DIR / "config").glob("*.json"))
    capture_dir = PACKAGE_DIR / "config" / "capture"
    if capture_dir.is_dir():
        config_paths += sorted(capture_dir.glob("*.json"))
    if not config_paths:
        raise BuildError(f"发布包缺少 JSON 配置目录：{PACKAGE_DIR / 'config'}")
    for config_path in config_paths:
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BuildError(f"无法读取 JSON 配置：{config_path}\n{exc}") from exc
        portable_data = convert(data)
        config_path.write_text(
            json.dumps(portable_data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    log(f"converted {converted} package config paths to {{APP_DIR}}")


def _seed_package_capture_configs() -> None:
    """发布包缺失抓包跑包配置文件时按代码默认值生成，保证 REQUIRED 可校验。"""

    from modules.config_services.capture_settings_manager import CaptureSettingsManager
    capture_dir = PACKAGE_DIR / "config" / "capture"
    capture_dir.mkdir(parents=True, exist_ok=True)
    seed = CaptureSettingsManager(capture_dir / ".seed.json")
    payload = seed.normalize({"crack": {}, "openwrt": {}})
    crack_settings, crack_ui = CaptureSettingsManager._split_crack_section(payload["crack"])
    openwrt_settings, openwrt_ui = CaptureSettingsManager._split_openwrt_section(payload["openwrt"])
    defaults = {
        "openwrt_settings": openwrt_settings,
        "openwrt_state": {"verified_bssids": {}},
        "openwrt_ui": openwrt_ui,
        "crack_settings": crack_settings,
        "crack_state": {"version": 2, "grouping_version": 2, "targets": [], "groups": [],
                        "root_order": []},
        "crack_ui": crack_ui,
    }
    for name, content in defaults.items():
        path = capture_dir / f"{name}.json"
        if not path.is_file():
            path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def clean_package_runtime_state() -> None:
    """清理不能随发布包分发的本机运行状态和 Python 缓存。

    返回值：无。
    副作用：重置发布包下载、破解和握手验证历史，删除首次运行提示标记，并删除发布包
    user_scripts 下的 ``__pycache__`` 目录和零散 ``.pyc`` 文件；不修改源码目录中的
    用户状态。
    """

    state_path = PACKAGE_DIR / "config" / "download_state.json"
    state_path.write_text(
        json.dumps({"paused": {}, "active": {}}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    first_launch_marker = PACKAGE_DIR / "config" / ".first_launch_done"
    first_launch_marker.unlink(missing_ok=True)
    crack_state_path = PACKAGE_DIR / "config" / "capture" / "crack_state.json"
    # 作废的老单文件不得随包发布（源码树里留着不管，只清发布副本）。
    for orphan in ("capture_settings.json", "capture_settings.crack-state.json"):
        (PACKAGE_DIR / "config" / orphan).unlink(missing_ok=True)
    # 仅删除发布副本的恢复记录和未提交快照，防止启动时恢复开发机历史。
    capture_dir = PACKAGE_DIR / "config" / "capture"
    if capture_dir.is_dir():
        for path in capture_dir.iterdir():
            if (path.name.startswith("crack_state.") and path.name != "crack_state.json") \
                    or path.suffix == ".tmp" or path.name.endswith(".recovery.json"):
                path.unlink()
    _seed_package_capture_configs()
    crack_state_path.write_text(
        json.dumps({"version": 2, "grouping_version": 2, "targets": [], "groups": [],
                    "root_order": []}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (capture_dir / "openwrt_state.json").write_text(
        json.dumps({"verified_bssids": {}}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 路由器地址可以作为普通默认值发布，但开发机的认证方式、私钥、记住密码和主机指纹
    # 属于本机身份状态，绝不能带给新用户。
    settings_path = capture_dir / "openwrt_settings.json"
    if settings_path.is_file():
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        if isinstance(settings, dict):
            settings["auth_method"] = "password"
            settings["private_key_path"] = ""
            settings["remember_password"] = False
            settings["trusted_host_fingerprints"] = {}
            for key in ("password", "private_key", "passphrase"):
                settings.pop(key, None)
        settings_path.write_text(
            json.dumps(settings, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    # 独立状态缺失时会回退到旧字段，因此破解目标账本只由状态文件承载；
    # 设置文件里绝不能出现目标分组键。
    crack_settings_path = capture_dir / "crack_settings.json"
    if crack_settings_path.is_file():
        crack = json.loads(crack_settings_path.read_text(encoding="utf-8"))
        if isinstance(crack, dict):
            for key in ("targets", "groups", "root_order", "grouping_version"):
                crack.pop(key, None)
            presets = crack.get("dictionary_presets")
            default = next((item for item in presets if isinstance(item, dict) and item.get("id") == "default"), {}) if isinstance(presets, list) and presets else {}
            dictionaries = default.get("dictionaries", []) if presets else crack.get("dictionaries", [])
            dictionaries = dictionaries if isinstance(dictionaries, list) else []
            crack["dictionaries"] = dictionaries
            # 最近选择目录属于本机状态；固定默认值避免坏令牌反复进入发布包。
            crack["dictionary_dir"] = ""
            crack["import_dir"] = ""
            crack["import_folder_dir"] = ""
            for section in ("handshake_conversion", "wordlist_tools"):
                if isinstance(crack.get(section), dict):
                    crack[section]["inputs"] = []
                    if section == "wordlist_tools":
                        crack[section]["target"] = ""
                        # 发布副本不继承开发机任务方式或恢复引用，首次启动采用统一默认值。
                        for field in ("operation", "resume_dir", "targets", "min_length", "max_length"):
                            crack[section].pop(field, None)
            crack["dictionary_presets"] = [{"id": "default", "name": default.get("name", "默认"), "dictionaries": dictionaries}]
            crack["selected_dictionary_presets"] = ["default"]
            crack["editing_dictionary_preset"] = "default"
            crack["compute_mode"] = "gpu"
            crack["try_ssid_password"] = True
            crack["gpu_device"] = ""
            crack_settings_path.write_text(
                json.dumps(crack, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        # 开发机残留的分割尺寸合计可能只有几十像素；发布包删掉这些键，
        # 首次启动走代码默认比例，避免信息面板吞掉设置区。
        ui_path = capture_dir / "crack_ui.json"
        if ui_path.is_file():
            ui = json.loads(ui_path.read_text(encoding="utf-8"))
            if isinstance(ui, dict):
                ui.pop("settings_splitter_sizes", None)
                ui.pop("info_splitter_sizes", None)
                ui_path.write_text(
                    json.dumps(ui, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )

    scripts_dir = PACKAGE_DIR / "user_scripts"
    # 仅规范发布副本的 BAT 行尾，保留原始编码和源码工作树。
    for script in scripts_dir.rglob("*.bat"):
        raw = script.read_bytes()
        normalized = raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        if normalized != raw:
            script.write_bytes(normalized)
    removed = 0
    for cache_dir in list(scripts_dir.rglob("__pycache__")):
        if cache_dir.is_dir():
            shutil.rmtree(cache_dir)
            removed += 1
    for bytecode in list(scripts_dir.rglob("*.pyc")):
        bytecode.unlink()
        removed += 1
    log(f"reset package runtime state and removed {removed} script cache entries")


def remove_unused_qt_dlls() -> None:
    """删除打包产物中不必要的 Qt6 DLL。

    以下 Qt6 DLL 是 QML/Quick/VirtualKeyboard 等纯 Widgets 应用不需要的模块，
    PyInstaller 的 hook 会错误收集它们。删除可节省约 10 MB 体积。

    返回值：无。
    副作用：从 resources/PySide6/ 下删除指定 DLL 文件。
    """

    pyside6_dir = RESOURCES_DIR / "PySide6"
    if not pyside6_dir.is_dir():
        return  # 目录不存在时静默跳过
    removed = 0
    for dll_name in REMOVE_QT6_DLLS:
        dll_path = pyside6_dir / dll_name
        if dll_path.is_file():
            size = dll_path.stat().st_size
            dll_path.unlink()
            log(f"removed unused Qt6 DLL: {dll_name} ({size / 1024 / 1024:.1f} MB)")
            removed += 1
    if removed:
        log(f"cleaned up {removed} unused Qt6 DLLs")


def parse_json_object(text: str) -> dict:
    """从脚本输出中提取第一个 JSON 对象。

    参数：text 是脚本 stdout 文本。
    返回值：解析出的 dict。
    副作用：无。
    """

    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _end = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise BuildError("脚本输出不是有效 JSON。")


def verify_capture_history(config_dir: Path | zipfile.Path) -> None:
    """只读校验发布目录或 ZIP 的配置，历史非空或格式无效时抛出 BuildError。"""

    def read_json(path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BuildError(f"Cannot read release history config: {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise BuildError(f"Invalid release history config: {path}")
        return data

    capture_dir = config_dir / "capture"
    # 作废的老单文件不得进包。
    for name in ("capture_settings.json", "capture_settings.crack-state.json"):
        if (config_dir / name).exists():
            raise BuildError(f"Release contains legacy capture config: {name}")
    # 未提交快照和临时文件不得进包（只用 name 判断，兼容 ZIP 路径）。
    for path in capture_dir.iterdir():
        name = path.name
        if (name.startswith("crack_state.") and name != "crack_state.json") \
                or name.endswith(".tmp") or name.endswith(".recovery.json"):
            raise BuildError(f"Release contains runtime snapshot: {path}")
    # 状态必须为空。
    if read_json(capture_dir / "openwrt_state.json").get("verified_bssids", {}) != {}:
        raise BuildError("Release contains runtime history: openwrt_state.verified_bssids")
    if read_json(capture_dir / "crack_state.json") != {
            "version": 2, "grouping_version": 2, "targets": [], "groups": [], "root_order": []}:
        raise BuildError("Invalid or nonempty release target state: crack_state.json")
    # 设置文件里不得出现目标账本与密码键。
    crack_settings = read_json(capture_dir / "crack_settings.json")
    for key in ("targets", "groups", "root_order", "grouping_version"):
        if key in crack_settings:
            raise BuildError(f"Release contains runtime history: crack_settings.{key}")
    openwrt_settings = read_json(capture_dir / "openwrt_settings.json")
    for key in ("password", "private_key", "passphrase"):
        if key in openwrt_settings:
            raise BuildError(f"Release contains credential key: openwrt_settings.{key}")


def verify_required_paths() -> None:
    """检查发布包关键文件是否存在。

    返回值：无。
    副作用：无。缺少文件时抛出 BuildError。
    """

    log("verify required files")
    missing = [path for path in REQUIRED_PATHS if not path.exists()]
    if missing:
        lines = "\n".join(str(path) for path in missing)
        raise BuildError(f"发布包缺少关键文件：\n{lines}")

    legacy_paths = [path for path in FORBIDDEN_LEGACY_PATHS if path.exists()]
    if legacy_paths:
        lines = "\n".join(str(path) for path in legacy_paths)
        raise BuildError(f"发布包仍包含已废弃的 PowerShell LocalGPO helper：\n{lines}")

    if (PACKAGE_DIR / "WinBoxScriptHost.exe").exists():
        raise BuildError("WinBoxScriptHost.exe 不能放在发布包根目录，请放入 resources。")

    root_markers = (str(ROOT_DIR).casefold(), ROOT_DIR.as_posix().casefold())
    text_suffixes = {".json", ".ini", ".py", ".bat", ".cmd", ".ps1"}
    leaked = []
    for base_dir in (PACKAGE_DIR / "config", PACKAGE_DIR / "user_scripts"):
        for path in base_dir.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in text_suffixes:
                continue
            raw = path.read_bytes()
            text = None
            for encoding in ("utf-8-sig", "gbk"):
                try:
                    text = raw.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            if text is not None and any(marker in text.casefold() for marker in root_markers):
                leaked.append(path)
    if leaked:
        lines = "\n".join(str(path) for path in leaked)
        raise BuildError(f"发布资源仍包含构建机项目路径，换电脑后可能无法使用：\n{lines}")

    state_path = PACKAGE_DIR / "config" / "download_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    if state.get("paused") or state.get("active"):
        raise BuildError("发布包包含构建机的下载任务状态。")
    verify_capture_history(PACKAGE_DIR / "config")
    if (PACKAGE_DIR / "config" / ".first_launch_done").exists():
        raise BuildError("发布包包含首次运行提示标记，新用户将不会收到桌面快捷方式确认。")
    if any((PACKAGE_DIR / "user_scripts").rglob("*.pyc")):
        raise BuildError("发布包 user_scripts 中仍包含 Python 缓存文件。")

    verify_openwrt_package_repository()

    invalid_bat = []
    for bat_path in (PACKAGE_DIR / "user_scripts").rglob("*.bat"):
        raw = bat_path.read_bytes()
        has_bom = raw.startswith(b"\xef\xbb\xbf")
        has_double_cr = b"\r\r\n" in raw
        has_non_crlf = raw.count(b"\n") != raw.count(b"\r\n")
        # GBK 文本偶尔会碰巧构成有效 UTF-8 字节序列。中文 BAT 已在前两行
        # 明确声明代码页，因此优先按声明解码，不能简单地先尝试 UTF-8。
        preamble = raw.split(b"\r\n", 2)
        declared_code_page = preamble[1].strip().lower() if len(preamble) > 1 else b""
        try:
            if re.match(rb"^chcp\s+936(?:\s|>|$)", declared_code_page):
                text = raw.decode("gbk")
                encoding = "gbk"
            elif re.match(rb"^chcp\s+65001(?:\s|>|$)", declared_code_page):
                text = raw.decode("utf-8")
                encoding = "utf-8"
            else:
                try:
                    text = raw.decode("utf-8")
                    encoding = "utf-8"
                except UnicodeDecodeError:
                    text = raw.decode("gbk")
                    encoding = "gbk"
        except UnicodeDecodeError:
            invalid_bat.append(f"{bat_path}：无法按声明代码页解码")
            continue

        reasons = []
        if has_bom:
            reasons.append("包含 UTF-8 BOM")
        if has_double_cr:
            reasons.append("包含双 CR 行尾")
        if has_non_crlf:
            reasons.append("未统一使用 CRLF 行尾")
        if "\ufffd" in text:
            reasons.append("包含替换符乱码")

        # 含中文的 BAT 必须在切换代码页前就关闭回显，避免 cmd 用错误代码页解析中文。
        if any("\u4e00" <= char <= "\u9fff" for char in text):
            expected_code_page = "65001" if encoding == "utf-8" else "936"
            lines = text.split("\r\n")
            first_line = lines[0].strip().lower() if lines else ""
            second_line = lines[1].strip() if len(lines) > 1 else ""
            chcp_pattern = rf"^chcp\s+{expected_code_page}(?:\s|>|$)"
            if first_line != "@echo off":
                reasons.append("第一行不是 @echo off")
            if not re.match(chcp_pattern, second_line, flags=re.IGNORECASE):
                reasons.append(f"第二行未设置 chcp {expected_code_page}")
        if reasons:
            invalid_bat.append(f"{bat_path}：{'；'.join(reasons)}")
    if invalid_bat:
        lines = "\n".join(invalid_bat)
        raise BuildError(f"发布包 BAT 编码、代码页或行尾不符合约定：\n{lines}")


def verify_openwrt_package_repository() -> None:
    """验证发布包内所有 OpenWrt manifest 和 IPK 哈希。

    未附带离线仓库时允许发布，由运行时提示缺少匹配套装；一旦存在 manifest，任何文件缺失、路径
    越界、大小或 SHA256 不符都使构建失败，避免发布损坏或混架构离线包。
    """

    root = PACKAGE_DIR / "bin" / "openwrt_packages"
    if not root.exists():
        log("OpenWrt offline repository not bundled; device-specific packages are not included")
        return
    if not root.is_dir():
        raise BuildError(f"OpenWrt 离线依赖路径不是目录：{root}")
    manifests = list(root.rglob("manifest.json"))
    if not manifests:
        raise BuildError(
            "发布包尚未包含任何 OpenWrt 离线依赖套装。请先登录测试路由器取得精确 profile，"
            "再运行 scripts/openwrt_packages/fetch_openwrt_packages.py。"
        )
    required_roots = {"aircrack-ng", "hcxdumptool", "reaver", "openssh-sftp-server"}
    for manifest_path in manifests:
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BuildError(f"OpenWrt 离线清单无法读取：{manifest_path}\n{exc}") from exc
        profile = data.get("device_profile")
        packages = data.get("packages")
        if data.get("package_system") != "opkg" or not isinstance(profile, dict) or not isinstance(packages, list):
            raise BuildError(f"OpenWrt 离线清单结构无效：{manifest_path}")
        package_names = {str(package.get("name", "")) for package in packages if isinstance(package, dict)}
        if not packages or not required_roots.issubset(package_names):
            missing = "、".join(sorted(required_roots - package_names))
            raise BuildError(f"OpenWrt 离线清单缺少根包：{manifest_path}\n{missing}")
        for package in packages:
            relative = Path(str(package.get("relative_path", "")))
            if relative.is_absolute() or relative.anchor or ".." in relative.parts:
                raise BuildError(f"OpenWrt 离线包路径不安全：{manifest_path} -> {relative}")
            package_path = (manifest_path.parent / relative).resolve()
            manifest_root = manifest_path.parent.resolve()
            if manifest_root not in package_path.parents:
                raise BuildError(f"OpenWrt 离线包路径越界：{manifest_path} -> {relative}")
            if not package_path.is_file():
                raise BuildError(f"OpenWrt 离线包缺失：{package_path}")
            expected_size = int(package.get("size", 0) or 0)
            if expected_size <= 0 or package_path.stat().st_size != expected_size:
                raise BuildError(f"OpenWrt 离线包大小不一致：{package_path}")
            expected_hash = str(package.get("sha256", "")).lower()
            if len(expected_hash) != 64:
                raise BuildError(f"OpenWrt 离线包缺少有效 SHA256：{package_path}")
            digest = hashlib.sha256()
            with package_path.open("rb") as file:
                for block in iter(lambda: file.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest().lower() != expected_hash:
                raise BuildError(f"OpenWrt 离线包 SHA256 不一致：{package_path}")
        unresolved = data.get("unresolved_requirements", [])
        invalid_unresolved = [
            item for item in unresolved
            if not isinstance(item, dict) or item.get("reason") != "device-provided"
        ]
        if invalid_unresolved:
            raise BuildError(f"OpenWrt 离线套装依赖闭包不完整：{manifest_path}")


def verify_gui_smoke_test(full=False) -> None:
    """验证最终 WinBox.exe 能加载 Qt 平台插件并构建主窗口。

    返回值无。副作用：短暂启动发布包的 --smoke-test 入口，不显示窗口、不启动
    常驻服务或下载；Qt 插件缺失、隐式导入遗漏、生成 UI 或主题资源失败会抛出
    BuildError，避免窗口版 exe 在用户机器静默退出。
    """

    log("verify packaged GUI smoke test")
    plugin_candidates = (
        RESOURCES_DIR / "PySide6" / "plugins" / "platforms" / "qwindows.dll",
        RESOURCES_DIR / "_internal" / "PySide6" / "plugins" / "platforms" / "qwindows.dll",
        PACKAGE_DIR / "PySide6" / "plugins" / "platforms" / "qwindows.dll",
    )
    if not any(path.is_file() for path in plugin_candidates):
        raise BuildError("发布包缺少 Qt Windows 平台插件 qwindows.dll。")
    result = subprocess.run(
        [
            str(PACKAGE_DIR / "WinBox.exe"),
            "--smoke-test",
            *(["--smoke-test-settings", "--smoke-test-capture"] if full else []),
        ],
        cwd=str(PACKAGE_DIR),
        capture_output=True,
        text=True,
        timeout=60,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip()
        raise BuildError(f"发布包 GUI 冒烟测试失败（退出码：{result.returncode}）：\n{detail}")


def verify_hashcat_arguments(root: Path) -> None:
    """用真实 EXE 解析实际后端参数；帮助宣称支持不等于 Windows 实际接受。"""
    from modules.crack_services.gpu_backend import backend_arguments
    for use_cuda, cpu_only in ((False, False), (True, False), (False, True)):
        result = subprocess.run([str(root / "hashcat.exe"), *backend_arguments(use_cuda, cpu_only=cpu_only), "--help"],
            cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
        if result.returncode:
            raise BuildError(f"Hashcat argument validation failed: {root}; CUDA={use_cuda}, CPU={cpu_only}\n"
                             f"{result.stderr or result.stdout}")
    log("Hashcat actual backend arguments accepted: OpenCL, CUDA and CPU policy")


def verify_packaged_hashcat(strict=False) -> None:
    """核验随包 hashcat 资源完整性和版本；只读文件，不执行 GPU 计算。"""

    source = ROOT_DIR / "bin" / "hashcat"
    packaged = PACKAGE_DIR / "bin" / "hashcat"
    verify_no_hashcat_cache(path.relative_to(PACKAGE_DIR) for path in PACKAGE_DIR.rglob("*"))
    checked = 0
    expected = set()
    for path in source.rglob("*"):
        if not path.is_file() or is_hashcat_runtime_cache(path.relative_to(ROOT_DIR)):
            continue
        target = packaged / path.relative_to(source)
        expected.add(path.relative_to(source))
        if not target.is_file() or path.stat().st_size != target.stat().st_size:
            raise BuildError(f"Hashcat package resource missing or changed: {target}")
        if strict and hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(target.read_bytes()).digest():
            raise BuildError(f"Hashcat package resource missing or changed: {target}")
        checked += 1
    if expected != {path.relative_to(packaged) for path in packaged.rglob("*") if path.is_file()}:
        raise BuildError("Hashcat package inventory differs from source.")
    for root in (source, packaged):
        try:
            result = subprocess.run(
                [str(root / "hashcat.exe"), "--version"], cwd=root,
                capture_output=True, text=True, encoding="utf-8", timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BuildError(f"Cannot verify hashcat version: {root}: {exc}") from exc
        if result.returncode or not re.fullmatch(r"v\d+\.\d+\.\d+\S*", result.stdout.strip()):
            raise BuildError(f"Invalid hashcat version: {root}: {result.stdout} {result.stderr}")
        if root == source:
            version = result.stdout.strip()
        elif result.stdout.strip() != version:
            raise BuildError("Packaged hashcat version differs from source.")
    verify_hashcat_arguments(packaged)
    log(f"hashcat {version}: {checked} resource files verified ({'SHA256' if strict else 'inventory/size'})")


def verify_no_hashcat_cache(paths) -> None:
    """拒绝发布目录或 ZIP 内的运行缓存，路径由调用方提供。"""
    for path in paths:
        if is_hashcat_runtime_cache(path):
            raise BuildError(f"Forbidden Hashcat runtime cache: {path}")


def remove_packaged_hashcat_cache() -> None:
    """仅移除发布副本中的已知缓存；源 bin 目录保持不变。"""
    for prefix in (PACKAGE_DIR, RESOURCES_DIR, PACKAGE_DIR / "_internal"):
        for relative in ("bin/hashcat/hashcat.dictstat2", "bin/hashcat/kernels"):
            path = prefix / relative
            if path.exists():
                remove_path(path)


def verify_packaged_ssh_dependencies() -> None:
    """验证最终 WinBox.exe 收集了 OpenWrt SSH 所需的二进制和 Python 模块。

    返回值无。副作用：启动打包版无界面 SSH 依赖自检入口，不连接网络、不读取密码。
    """

    log("verify packaged OpenWrt SSH dependencies")
    result = subprocess.run(
        [str(PACKAGE_DIR / "WinBox.exe"), "--smoke-test-ssh-dependencies"],
        cwd=str(PACKAGE_DIR),
        capture_output=True,
        text=True,
        timeout=30,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip()
        raise BuildError(f"发布包缺少 OpenWrt SSH 依赖：\n{detail}")


def verify_local_gpo_hidden_entry() -> None:
    """验证打包版 LocalGPO 隐藏入口可加载且不依赖外置 PS1。

    返回值无。副作用：只在临时目录写请求/结果 JSON，并启动一次不提权、不修改策略的
    self_test；隐藏导入或参数分派失败时抛出 BuildError。
    """

    log("verify packaged LocalGPO hidden entry")
    with tempfile.TemporaryDirectory(prefix="winbox-localgpo-build-") as temp_dir:
        request_path = Path(temp_dir) / "request.json"
        result_path = Path(temp_dir) / "result.json"
        request_path.write_text('{"operation":"self_test"}\n', encoding="utf-8")
        result = subprocess.run(
            [
                str(PACKAGE_DIR / "WinBox.exe"),
                "--local-gpo-firewall",
                str(request_path),
                str(result_path),
            ],
            cwd=str(PACKAGE_DIR),
            capture_output=True,
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        if result.returncode != 0 or not result_path.is_file():
            raise BuildError(f"打包版 LocalGPO 隐藏入口失败，退出码：{result.returncode}")
        try:
            payload = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BuildError(f"打包版 LocalGPO 隐藏入口结果无效：{exc}") from exc
        if not payload.get("success") or not payload.get("self_test") or payload.get("backend") != "python-localgpo":
            raise BuildError(f"打包版 LocalGPO 隐藏入口自检失败：{payload}")


def _decode_script_text(path: Path) -> str | None:
    """按项目支持的编码读取脚本，无法识别时返回 None。"""

    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


def _iter_software_nodes(items):
    """递归遍历软件配置树中的软件节点。"""

    for item in items:
        if item.get("type") == "folder":
            yield from _iter_software_nodes(item.get("children", []))
        elif item.get("type") == "software":
            yield item


def _package_script_path(value: str) -> Path:
    """把发布配置中的 {APP_DIR} 脚本路径解析为包内实际路径。"""

    text = str(value or "").strip().replace("{APP_DIR}", str(PACKAGE_DIR))
    return Path(text)


def _iter_app_dir_references(value, location="$"):
    """递归找出 JSON 中引用 ``{APP_DIR}`` 的字符串。

    参数：value 是已解析的 JSON 数据；location 用于构造便于定位的字段路径。
    返回值：逐项产出 ``(字段路径, 原始值)``。
    副作用：无。
    """

    if isinstance(value, dict):
        for key, item in value.items():
            yield from _iter_app_dir_references(item, f"{location}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _iter_app_dir_references(item, f"{location}[{index}]")
    elif isinstance(value, str) and "{APP_DIR}" in value:
        yield location, value


def verify_config_resource_references() -> None:
    """验证全部 JSON 配置中的包内资源引用。

    ``software_items.json`` 之外的常用设置、快捷命令和常用文件也可能引用脚本、
    图标或工作目录。发布前统一校验所有 ``{APP_DIR}`` 路径，防止只检查下载项而
    漏掉设置入口。

    返回值：无。副作用：只读取发布包 JSON；无效引用时抛出 BuildError。
    """

    log("verify configured package resource references")
    package_root = PACKAGE_DIR.resolve(strict=False)
    invalid = []
    for config_path in sorted((PACKAGE_DIR / "config").glob("*.json")):
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            invalid.append(f"{config_path}：无法读取 JSON：{exc}")
            continue
        for location, raw_value in _iter_app_dir_references(data):
            resolved = Path(raw_value.replace("{APP_DIR}", str(PACKAGE_DIR))).resolve(strict=False)
            try:
                resolved.relative_to(package_root)
            except ValueError:
                invalid.append(f"{config_path.name}{location}：{raw_value} 越出了发布包目录")
                continue
            if not resolved.exists():
                invalid.append(f"{config_path.name}{location}：引用资源不存在：{resolved}")
    if invalid:
        raise BuildError("发布配置引用的包内资源无效：\n" + "\n".join(invalid))


def verify_config_script_references() -> None:
    """验证发布配置引用的下载、更新和后置脚本都随包存在。

    返回值：无。副作用：只读取 software_items.json 和文件状态；发现空路径、
    非法类型或缺失资源时抛出 BuildError，避免发布后才暴露脚本丢失问题。
    """

    log("verify configured script references")
    config_path = PACKAGE_DIR / "config" / "software_items.json"
    data = json.loads(config_path.read_text(encoding="utf-8"))
    missing = []
    invalid = []
    for node in _iter_software_nodes(data.get("items", [])):
        update = node.get("update", {}) or {}
        entries = [
            ("下载脚本", node.get("script", ""), node.get("script_type", "")),
            ("更新脚本", update.get("update_script", ""), update.get("update_script_type", "")),
        ]
        if update.get("run_post_script"):
            entries.append(("后置脚本", update.get("post_script", ""), update.get("post_script_type", "")))
        for label, value, script_type in entries:
            if not value:
                if label == "下载脚本" or (label == "更新脚本" and update.get("strategy") == "custom_script"):
                    invalid.append(f"{node.get('name', '')}：{label}为空")
                continue
            path = _package_script_path(value)
            if not path.is_file():
                missing.append(f"{node.get('name', '')}：{label} {path}")
            elif script_type not in ("python", "bat"):
                invalid.append(f"{node.get('name', '')}：{label}类型无效：{script_type}")
    if missing or invalid:
        details = "\n".join([*missing, *invalid])
        raise BuildError(f"发布配置引用的脚本无效：\n{details}")


def verify_network_bat_curl_usage() -> None:
    """检查包含网络 URL 的下载 BAT 是否使用 WinBox 内置 curl。

    返回值：无。副作用：只读取下载 BAT。网络入口必须显式引用 WINBOX_CURL；
    单纯 call 公共脚本且不含 URL 的包装 BAT 不会被误判。
    """

    log("verify network BAT curl usage")
    invalid = []
    for path in (PACKAGE_DIR / "user_scripts" / "download_link" / "bat").rglob("*.bat"):
        text = _decode_script_text(path)
        if text is None:
            invalid.append(f"无法识别脚本编码：{path}")
            continue
        lower = text.lower()
        network_command_tokens = ("curl ", "curl.exe", "invoke-webrequest", "invoke-restmethod", "webclient", "wget ")
        if (
            ("http://" in lower or "https://" in lower)
            and any(token in lower for token in network_command_tokens)
            and "%winbox_curl%" not in lower
        ):
            invalid.append(str(path))
    if invalid:
        raise BuildError("以下联网下载 BAT 未使用 %WINBOX_CURL%：\n" + "\n".join(invalid))


def _collect_script_imports() -> list[str]:
    """收集内置 Python 脚本的静态导入，用于脚本宿主无联网导入自检。

    返回值：去重排序后的模块名列表；相对导入和 ``__future__`` 不属于宿主依赖，
    会被忽略。
    副作用：只读取和解析 user_scripts 下的 Python 文件。
    """

    scripts_dir = PACKAGE_DIR / "user_scripts"
    # 用户脚本可以通过 ``from 下载_VMware import ...`` 这类同目录导入复用逻辑。
    # 运行时脚本宿主会把目标脚本目录加入 sys.path，但构建自检在临时目录执行，不能把
    # 这些随包源码模块误当成 site-packages 依赖去 import。
    local_modules = {script.stem for script in scripts_dir.rglob("*.py")}
    modules = {"requests"}
    for script in scripts_dir.rglob("*.py"):
        try:
            tree = ast.parse(script.read_text(encoding="utf-8"), filename=str(script))
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            raise BuildError(f"无法解析 Python 脚本导入：{script}\n{exc}") from exc
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(
                    alias.name for alias in node.names
                    if alias.name.split(".", 1)[0] not in local_modules
                )
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                if node.module.split(".", 1)[0] not in local_modules:
                    modules.add(node.module)
    return sorted(module for module in modules if module != "__future__")


def verify_script_host_imports(host: Path) -> None:
    """用打包后的脚本宿主导入内置脚本依赖和承诺支持的 requests。

    参数：host 是发布包中的 WinBoxScriptHost.exe。
    返回值：无。
    副作用：在临时目录创建一次性 Python 脚本并启动宿主；不联网、不修改发布包。
    """

    modules = _collect_script_imports()
    source = "\n".join(f"import {module}" for module in modules)
    source += "\nfrom pathlib import Path\n"
    source += f"for script in Path({str(PACKAGE_DIR / 'user_scripts')!r}).rglob('*.py'):\n"
    source += "    compile(script.read_bytes(), str(script), 'exec')\n"
    source += "\nprint('{\\\"success\\\": true, \\\"self_test\\\": true}')\n"
    with tempfile.TemporaryDirectory(prefix="winbox-host-import-") as temp_dir:
        script = Path(temp_dir) / "verify_imports.py"
        script.write_text(source, encoding="utf-8")
        result = subprocess.run(
            [str(host), str(script)],
            cwd=temp_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
    if result.returncode:
        output = (result.stderr or result.stdout or "").strip()
        raise BuildError(f"WinBoxScriptHost 缺少内置脚本依赖：\n{output}")
    data = parse_json_object(result.stdout)
    if data != {"success": True, "self_test": True}:
        raise BuildError("Script host returned invalid self-test JSON.")
    log(f"script host imports ok: {len(modules)} modules")


def verify_script_host(full=False) -> None:
    """验证隐藏脚本宿主可以执行内置 Python 检测脚本。

    返回值：无。
    副作用：会启动 resources/WinBoxScriptHost.exe 执行 SCRIPT_CHECKS 中的脚本。
    """

    log("verify Python script host")
    host = RESOURCES_DIR / "WinBoxScriptHost.exe"
    verify_script_host_imports(host)
    if not full:
        return

    for script in SCRIPT_CHECKS:
        if not script.is_file():
            raise BuildError(f"缺少验证脚本：{script}")
        result = subprocess.run(
            [str(host), str(script)],
            cwd=script.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        output = (result.stdout or "").strip()
        data = parse_json_object(output)
        if result.returncode != 0 and data.get("success") is not False:
            raise BuildError(f"脚本执行失败：{script}\n{result.stderr or output}")
        if "name" not in data:
            raise BuildError(f"脚本 JSON 缺少 name 字段：{script}")
        log(f"script ok: {data.get('name')} {data.get('version', '')}")

    for script in UPDATE_SCRIPT_CHECKS:
        if not script.is_file():
            raise BuildError(f"缺少更新脚本：{script}")
        result = subprocess.run(
            [str(host), str(script), "--winbox-self-test"],
            cwd=script.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        output = (result.stdout or "").strip()
        data = parse_json_object(output)
        if result.returncode != 0 or not data.get("success") or not data.get("self_test"):
            raise BuildError(f"更新脚本自检失败：{script}\n{result.stderr or output}")
        log(f"update script ok: {data.get('name', script.name)}")

    for script in BAT_SCRIPT_CHECKS:
        if not script.is_file():
            raise BuildError(f"缺少 BAT 验证脚本：{script}")
        result = subprocess.run(
            "cmd.exe /d /s /c call " + subprocess.list2cmdline([str(script), "--winbox-self-test"]),
            cwd=script.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        output = (result.stdout or "").strip()
        data = parse_json_object(output)
        if result.returncode != 0 or not data.get("success") or not data.get("self_test"):
            raise BuildError(f"BAT 脚本自检失败：{script}\n{result.stderr or output}")
        log(f"bat script ok: {data.get('name', script.name)}")


def package_size_mb() -> float:
    """计算发布包总大小。

    返回值：dist/WinBox 下所有文件大小，单位 MB。
    副作用：无。
    """

    total = 0
    for path in PACKAGE_DIR.rglob("*"):
        if path.is_file():
            total += path.stat().st_size
    return total / 1024 / 1024


def make_zip(compresslevel=9) -> Path:
    """把 dist/WinBox 完整发布目录压缩为 ZIP。

    文件名沿用历史约定 ``WinBox_YYYYMMDD_HHmm.zip``（精确到分钟），例如
    WinBox_20260910_1735.zip；同分钟重名时拒绝覆盖已有交付。

    返回值：生成的 ZIP 文件路径。
    副作用：在 dist/ 生成 WinBox_<时间戳>.zip。
    """

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    zip_path = DIST_DIR / f"WinBox_{stamp}.zip"
    log(f"create delivery zip: {zip_path.name}")
    archive_root = APP_NAME
    count = 0
    with zipfile.ZipFile(zip_path, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=compresslevel) as archive:
        for path in sorted(PACKAGE_DIR.rglob("*")):
            if not path.is_file():
                continue
            archive.write(path, f"{archive_root}/{path.relative_to(PACKAGE_DIR).as_posix()}")
            count += 1
    total_size = zip_path.stat().st_size / 1024 / 1024
    log(f"zip ready: {zip_path} ({count} files, {total_size:.1f} MB)")
    return zip_path


def verify_zip(zip_path: Path) -> None:
    """验证交付 ZIP 的完整性和关键文件。

    参数：zip_path 是要校验的 ZIP 文件路径。
    返回值：无。ZIP 损坏或缺少关键文件时抛出 BuildError。
    副作用：无，只读取 ZIP 内容。
    """

    log("verify delivery zip integrity")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            bad = archive.testzip()
            if bad is not None:
                raise BuildError(f"交付 ZIP 校验失败：{bad}")
            names = archive.namelist()
            verify_no_hashcat_cache(names)
            files = {f"{APP_NAME}/{p.relative_to(PACKAGE_DIR).as_posix()}": p.stat().st_size
                     for p in PACKAGE_DIR.rglob("*") if p.is_file()}
            entries = {info.filename: info.file_size for info in archive.infolist()}
            if len(entries) != len(names) or entries != files:
                raise BuildError("ZIP inventory or file sizes differ from release directory.")
            missing = []
            for required in REQUIRED_PATHS:
                name = f"{APP_NAME}/{required.relative_to(PACKAGE_DIR).as_posix()}"
                if name not in entries and not any(item.startswith(name + "/") for item in entries):
                    missing.append(required.name)
            if missing:
                raise BuildError(f"交付 ZIP 缺少关键文件：{', '.join(sorted(set(missing)))}")
            verify_capture_history(zipfile.Path(archive, f"{APP_NAME}/config/"))
    except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise BuildError(f"交付 ZIP 无法读取：{zip_path}\n{exc}") from exc
    log(f"zip ok: {zip_path.name}")


def main() -> int:
    """构建发布包主流程。

    返回值：0 表示成功，1 表示失败。
    副作用：生成 dist/WinBox 发布包和 dist/WinBox_<时间戳>.zip。
    """

    if __package__:
        from .release_pipeline import run
    else:
        from release_pipeline import run
    return run(sys.modules[__name__])


if __name__ == "__main__":
    raise SystemExit(main())
