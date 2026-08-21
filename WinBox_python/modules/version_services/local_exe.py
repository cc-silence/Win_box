"""本地 EXE 路径辅助工具。

主要作用：从软件项配置中归一化版本检测 EXE 路径，并推断可能存在的本地 exe。

输入参数：软件节点字典或其中的 version_check 字典。

返回值：返回去重后的路径列表，或存在的本地 exe 路径字符串。

副作用：只读取路径是否存在，不写配置、不执行 exe、不修改 UI。
"""

from pathlib import Path

from modules.config_manager import resolve_portable_path


def version_check_exe_paths(version_check: dict) -> list[str]:
    """返回当前版本检测配置中的 EXE 路径列表。"""

    paths = []
    raw_paths = version_check.get("exe_paths", [])
    if isinstance(raw_paths, str):
        raw_paths = [raw_paths]
    if isinstance(raw_paths, list):
        paths.extend(str(value or "").strip() for value in raw_paths)
    exe_path = str(version_check.get("exe_path", "") or "").strip()
    if exe_path:
        paths.insert(0, exe_path)
    result = []
    seen = set()
    for path in paths:
        if not path or path in seen:
            continue
        result.append(path)
        seen.add(path)
    return result


def find_local_exe_path(node: dict) -> str | None:
    """从软件节点配置中找出可能存在的本地 exe 路径。"""

    vc = node.get("version_check", {})
    if vc.get("method") == "exe":
        exe_paths = version_check_exe_paths(vc)
        for exe in exe_paths:
            path = resolve_portable_path(exe)
            if path.is_file():
                return str(path)

    uc = node.get("update", {})
    target_dirs = [str(uc.get("target_dir", "") or "").strip()]
    raw_target_dirs = uc.get("target_dirs", [])
    if isinstance(raw_target_dirs, str):
        raw_target_dirs = [raw_target_dirs]
    if isinstance(raw_target_dirs, list):
        target_dirs.extend(str(value or "").strip() for value in raw_target_dirs)
    process_names = uc.get("process_names", "")
    if process_names:
        for target_dir in dict.fromkeys(path for path in target_dirs if path):
            for pname in str(process_names).replace(";", ",").split(","):
                pname = pname.strip()
                if pname:
                    candidate = str(resolve_portable_path(target_dir) / pname)
                    if Path(candidate).is_file():
                        return candidate
    return None
