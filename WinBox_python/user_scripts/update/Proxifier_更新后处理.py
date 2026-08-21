"""Proxifier 更新后许可证配置脚本。

主要作用：在 Proxifier 更新成功后检查目标目录中的 Settings.ini；已有完整 License
分段时不修改，缺失或不完整时补齐许可证字段。

参数：
    sys.argv[1]：下载包路径，本脚本不直接使用。
    sys.argv[2]：安装目录，本脚本不直接使用。
    sys.argv[3]：更新目标目录，通常是 C:\\software\\Proxifier。
    sys.argv[4]：软件名称，本脚本不直接使用。
    sys.argv[5]：WinBox 为本次更新创建的可写工作目录。

返回值：成功返回 0；目标目录不存在、配置不是 UTF-8 或无法安全替换文件时返回非 0。
副作用：首次安装时会短暂启动并正常关闭 Proxifier，让程序自行创建 Settings.ini；许可证缺失或
    不完整时替换该文件；临时文件只写入第 5 个参数。
调用限制：必须作为 WinBox 的“更新后运行自定义脚本”执行，且更新目标只能有一个目录。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path


LICENSE_OWNER = "user"
LICENSE_KEY = "L6Z8A-XY2J4-BTZ3P-ZZ7DF-A2Q9C"
UTF8_BOM = b"\xef\xbb\xbf"
LICENSE_SECTION_PATTERN = re.compile(r"^\s*\[License\]\s*$", re.IGNORECASE)
SECTION_PATTERN = re.compile(r"^\s*\[[^]]+\]\s*$")


def _line_content(line: str) -> str:
    """移除单行末尾换行符，保留行内所有配置字符。

    参数：line 是由 splitlines(keepends=True) 返回的单行文本。
    返回值：不含 CRLF/LF 的行内容。
    副作用：无。该函数只服务 INI 分段和字段识别，不能用 strip() 误删字段值。
    """

    return line.rstrip("\r\n")


def _detect_newline(text: str) -> str:
    """检测原 INI 的换行风格，保证新增字段不混用行尾。

    参数：text 是已按 UTF-8 解码的完整 Settings.ini。
    返回值：原文件含 CRLF 时返回 CRLF，否则返回 LF。
    副作用：无。
    """

    return "\r\n" if "\r\n" in text else "\n"


def _license_section_bounds(lines: list[str]) -> tuple[int, int] | None:
    """查找唯一的 License 分段及其结束位置。

    参数：lines 是保留换行符的 INI 行列表。
    返回值：找到时返回 (分段标题行索引, 下一分段前的索引)；未找到返回 None。
    副作用：分段重复时抛出 ValueError，避免修改语义不确定的配置文件。
    """

    starts = [index for index, line in enumerate(lines) if LICENSE_SECTION_PATTERN.match(_line_content(line))]
    if not starts:
        return None
    if len(starts) > 1:
        raise ValueError("Settings.ini 含有多个 [License] 分段，无法安全判断应修改哪一段")
    start = starts[0]
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if SECTION_PATTERN.match(_line_content(lines[index])):
            end = index
            break
    return start, end


def _field_index_and_value(lines: list[str], start: int, end: int, name: str) -> tuple[int | None, str]:
    """在指定 INI 分段中查找字段位置和字段值。

    参数：lines 是 INI 行列表；start/end 限定当前分段；name 是字段名。
    返回值：字段存在时返回 (行索引, 去除首尾空白后的值)，不存在时返回 (None, "")。
    副作用：字段重复时抛出 ValueError，避免覆盖用户难以判断的多份许可证数据。
    """

    pattern = re.compile(rf"^\s*{re.escape(name)}\s*=(.*)$", re.IGNORECASE)
    matched: list[tuple[int, str]] = []
    for index in range(start + 1, end):
        match = pattern.match(_line_content(lines[index]))
        if match:
            matched.append((index, match.group(1).strip()))
    if len(matched) > 1:
        raise ValueError(f"[License] 分段含有多个 {name}= 字段，无法安全补齐许可证")
    return matched[0] if matched else (None, "")


def _with_license(text: str) -> tuple[str, str]:
    """根据现有 License 分段返回更新后的 INI 内容和处理结果。

    参数：text 是完整的 UTF-8 Settings.ini 文本。
    返回值：(新文本, 状态说明)；已有完整非空 Owner/Key 时原样返回。
    副作用：无。字段缺失或为空时会在内存中补齐 Owner 和 Key，但不直接写文件。
    """

    newline = _detect_newline(text)
    lines = text.splitlines(keepends=True)
    bounds = _license_section_bounds(lines)
    if bounds is None:
        # 文件末尾必须先有换行，避免 [License] 粘到原来的最后一行配置。
        if lines and not lines[-1].endswith(("\r\n", "\n")):
            lines[-1] += newline
        if lines and _line_content(lines[-1]).strip():
            lines.append(newline)
        lines.extend(
            [
                f"[License]{newline}",
                f"Owner={LICENSE_OWNER}{newline}",
                f"Key={LICENSE_KEY}{newline}",
            ]
        )
        return "".join(lines), "未找到 [License] 分段，已在文件末尾添加许可证。"

    start, end = bounds
    owner_index, owner_value = _field_index_and_value(lines, start, end, "Owner")
    key_index, key_value = _field_index_and_value(lines, start, end, "Key")
    if owner_value and key_value:
        return text, "已存在完整许可证配置，跳过写入。"

    # “补齐”按完整许可证对处理：只要任一字段缺失或为空，就把 Owner/Key 写成同一组值。
    if owner_index is not None:
        lines[owner_index] = f"Owner={LICENSE_OWNER}{newline}"
    if key_index is not None:
        lines[key_index] = f"Key={LICENSE_KEY}{newline}"

    missing_lines = []
    if owner_index is None:
        missing_lines.append(f"Owner={LICENSE_OWNER}{newline}")
    if key_index is None:
        missing_lines.append(f"Key={LICENSE_KEY}{newline}")
    if missing_lines:
        # 分段最后一行原本无行尾时先补行尾，再插入缺失字段，保证 INI 行边界正确。
        if end > start + 1 and not lines[end - 1].endswith(("\r\n", "\n")):
            lines[end - 1] += newline
        lines[end:end] = missing_lines
    return "".join(lines), "[License] 分段不完整，已补齐许可证。"


def _write_utf8_atomically(settings_path: Path, workspace: Path, content: str, had_bom: bool) -> None:
    """从工作目录临时文件安全替换 UTF-8 Settings.ini。

    参数：settings_path 是最终配置文件；workspace 是本次 WinBox 可写工作目录；content 是新文本；
    had_bom 表示原文件是否含 UTF-8 BOM。
    返回值：无。
    副作用：在 workspace 创建临时文件，成功后通过 os.replace 替换 Settings.ini。
    限制：工作目录与 Settings.ini 不在同一卷时 os.replace 会失败并保留原文件，脚本会报错而不降级
    为可能损坏配置的直接覆盖写入。
    """

    workspace.mkdir(parents=True, exist_ok=True)
    encoded = (UTF8_BOM if had_bom else b"") + content.encode("utf-8")
    temp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix="Proxifier_Settings_",
            suffix=".tmp",
            dir=workspace,
            delete=False,
        ) as temp_file:
            temp_name = temp_file.name
            temp_file.write(encoded)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(temp_name, settings_path)
    except OSError as exc:
        if temp_name:
            Path(temp_name).unlink(missing_ok=True)
        raise RuntimeError(f"无法安全替换 Settings.ini：{exc}") from exc


def _wait_for_settings(settings_path: Path, timeout_seconds: float) -> bool:
    """在限定时间内等待 Proxifier 自行创建 Settings.ini。

    参数：settings_path 是预期生成的配置文件；timeout_seconds 是最长等待秒数。
    返回值：文件出现且为普通文件时返回 True，超时返回 False。
    副作用：只轮询文件状态，不修改文件、进程或配置。
    """

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if settings_path.is_file():
            return True
        time.sleep(0.25)
    return settings_path.is_file()


def _wait_for_settings_stable(settings_path: Path, timeout_seconds: float) -> bool:
    """等待 Settings.ini 内容趋于稳定，避免在程序仍在写入时结束进程损坏文件。

    参数：settings_path 是预期生成的配置文件；timeout_seconds 是最长等待秒数。
    返回值：连续两次采样文件大小一致且非空时返回 True，超时返回 False。
    副作用：只轮询文件状态，不修改文件、进程或配置。
    """

    deadline = time.monotonic() + timeout_seconds
    previous_size = -1
    while time.monotonic() < deadline:
        try:
            size = settings_path.stat().st_size
        except OSError:
            return False
        if size > 0 and size == previous_size:
            return True
        previous_size = size
        time.sleep(0.4)
    return False


def _terminate_process(process: subprocess.Popen[object]) -> None:
    """确保本脚本启动的 Proxifier 进程真正结束，避免它退出时覆盖许可证。

    参数：process 是本脚本通过 Popen 启动的 Proxifier 进程。
    返回值：无；结束时该进程已退出。
    副作用：先请求关闭主窗口，短等待后仍未退出则用 taskkill 强制结束；进程树一并结束。
    调用限制：只能在 Settings.ini 已稳定落盘后调用，此时强制结束不会丢失已经写好的配置；
    本函数可重复调用，进程已退出时直接返回。
    """

    if process.poll() is not None:
        return

    # 先礼貌请求关闭主窗口。Proxifier 是托盘常驻程序，WM_CLOSE 通常只关窗不退进程，
    # 因此只做短暂等待，不依赖它成功退出。
    try:
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                (
                    "$p = Get-Process -Id ([int]$args[0]) -ErrorAction SilentlyContinue; "
                    "if ($null -ne $p) { $p.CloseMainWindow() | Out-Null }"
                ),
                str(process.pid),
            ],
            capture_output=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
    except (OSError, subprocess.SubprocessError):
        # 请求关闭失败不阻塞后续强制结束。
        pass
    try:
        process.wait(timeout=3)
        return
    except subprocess.TimeoutExpired:
        pass

    # 仍未退出：文件已稳定落盘，强制结束进程树，不让它稍后把许可证覆盖掉。
    try:
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"无法结束已启动的 Proxifier 进程：{exc}") from exc
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        raise RuntimeError("结束 Proxifier 进程超时，请手动关闭后重试更新")


def _initialize_settings_file(target_dir: Path, settings_path: Path) -> None:
    """首次安装时启动一次 Proxifier，让它生成 Settings.ini，再安全结束该进程。

    参数：target_dir 是 Proxifier 解压后的目录；settings_path 是预期生成的配置文件。
    返回值：无；成功时 Settings.ini 已存在且进程已结束。
    副作用：启动并结束本脚本创建的 Proxifier 进程，不会处理用户已有的 Proxifier 进程。
    调用限制：只在 Settings.ini 缺失时调用；任何失败都会先清掉自己启动的进程再抛出
    RuntimeError，调用方不会写入许可证。
    """

    executable = target_dir / "Proxifier.exe"
    if not executable.is_file():
        raise RuntimeError(f"未找到 Proxifier 主程序：{executable}")
    try:
        process = subprocess.Popen(
            [str(executable)],
            cwd=str(target_dir),
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP") else 0,
        )
    except OSError as exc:
        raise RuntimeError(f"无法启动 Proxifier 以初始化配置：{exc}") from exc

    try:
        # Proxifier 在启动运行阶段就会创建 Settings.ini，不需要等它退出。
        if not _wait_for_settings(settings_path, 25):
            raise RuntimeError("Proxifier 启动后未生成 Settings.ini，未写入许可证")
        if not _wait_for_settings_stable(settings_path, 5):
            raise RuntimeError("Settings.ini 仍在写入中，为安全起见未写入许可证")
        # 文件已稳定落盘，此刻结束进程不会丢失配置；结束后进程无法再覆盖我们写入的许可证。
        _terminate_process(process)
        if not settings_path.is_file():
            raise RuntimeError("Proxifier 结束后 Settings.ini 消失，未写入许可证")
    except BaseException:
        # 任何失败都要清掉自己启动的进程，不能把 Proxifier 留在用户桌面。
        _terminate_process(process)
        raise


def main() -> int:
    """执行 Proxifier 更新后的许可证检查与补齐。

    参数来自 sys.argv，详见模块说明。返回值为进程退出码。
    副作用：仅在确认 Settings.ini 为 UTF-8 且许可证缺失/不完整时写入配置文件。
    """

    if len(sys.argv) < 6:
        print("后置脚本参数不完整，缺少目标目录或工作目录。")
        return 1
    target_dir = Path(sys.argv[3])
    workspace = Path(sys.argv[5])
    if not target_dir.is_dir():
        print(f"未找到 Proxifier 更新目标目录：{target_dir}")
        return 1
    settings_path = target_dir / "Settings.ini"
    if settings_path.exists() and not settings_path.is_file():
        print(f"Proxifier 配置路径不是文件：{settings_path}")
        return 1

    try:
        # 便携版首次解压通常没有 Settings.ini，必须让 Proxifier 自己初始化，不能伪造空配置。
        if not settings_path.is_file():
            _initialize_settings_file(target_dir, settings_path)
        raw = settings_path.read_bytes()
        had_bom = raw.startswith(UTF8_BOM)
        text = raw[len(UTF8_BOM):].decode("utf-8") if had_bom else raw.decode("utf-8")
        updated_text, message = _with_license(text)
        if updated_text != text:
            _write_utf8_atomically(settings_path, workspace, updated_text, had_bom)
        print(message)
        return 0
    except (OSError, UnicodeDecodeError, ValueError, RuntimeError) as exc:
        print(f"Proxifier 许可证配置失败：{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
