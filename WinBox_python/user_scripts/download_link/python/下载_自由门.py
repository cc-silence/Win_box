"""获取自由门 (Freegate) 最新版本和 Windows 压缩包下载链接。

自由门通过 GitHub 仓库 freegate-release/website 的 gh-pages 分支发布更新，
压缩包文件直接提交到 gh-pages/files/ 目录下。
本脚本通过 GitHub Web UI（非 Contents API）列出该目录，
找到最新的 .zip 文件并构造下载链接，避免 API 限流。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from typing import Dict, List, Tuple


# ==================== 用户常改配置区 ====================
SOFTWARE_NAME = "自由门"
GITHUB_OWNER = "freegate-release"
GITHUB_REPO = "website"
# GitHub Web UI 目录页（非 API 端点，无限流风险）
TREE_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/tree/gh-pages/files"
# 下载用 raw 链接
DOWNLOAD_HOST = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/raw/gh-pages/files"
RELEASE_PAGE = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}"
# 自由门版本号格式：fg + 数字 + 可选字母后缀，如 fg804p.zip、fg805p.zip。
# 注意排除非版本的文件（如 fgp.zip、u.zip），要求 fg 后面必须有数字。
VERSION_ZIP_PATTERN = re.compile(r"^(fg)?(\d+)([a-zA-Z]*)\.zip$", re.IGNORECASE)


def _find_winbox_curl() -> str:
    """读取 ScriptRunner 注入的 WinBox 内置 curl 路径。"""
    env_path = os.environ.get("WINBOX_CURL")
    if env_path and os.path.isfile(env_path):
        return env_path
    fail("未检测到 WinBox 内置 curl 环境（WINBOX_CURL 缺失或文件不存在）")


def output_json(payload: Dict[str, object], exit_code: int = 0) -> None:
    """输出 WinBox 后续执行器可以直接解析的 JSON。"""
    print(json.dumps(payload, ensure_ascii=False, indent=2), flush=True)
    os._exit(exit_code)


def fail(message: str, **extra: object) -> None:
    """统一输出失败 JSON，并使用非 0 退出码告诉调用方脚本失败。"""
    payload: Dict[str, object] = {"success": False, "name": SOFTWARE_NAME, "error": message}
    payload.update(extra)
    output_json(payload, 1)


def fetch_filenames() -> List[str]:
    """通过 GitHub Web UI 目录页获取文件名列表，不调用 Contents API。

    使用 WINBOX_CURL 发起请求（curl 忽略代理 SSL 中间人问题），
    从 HTML 中提取 blob 链接里的文件名，去重后返回。
    """
    curl = _find_winbox_curl()
    try:
        result = subprocess.run(
            [curl, "-k", "-sL", TREE_URL],
            capture_output=True, timeout=30,
        )
        html = result.stdout.decode("utf-8", errors="replace")
    except Exception as err:
        fail(f"请求 GitHub 目录页失败：{err}", source=TREE_URL)

    if not html or "freegate-release" not in html:
        fail("GitHub 目录页返回内容为空或格式异常。", source=TREE_URL)

    # 提取 blob 链接中的文件名（GitHub 每个文件在 HTML 中出现两次：图标+名称）
    raw_names = re.findall(
        r'href="/' + GITHUB_OWNER + r'/' + GITHUB_REPO
        + r'/blob/gh-pages/files/([^"]+)"',
        html,
    )
    # 去重保持顺序
    seen = set()
    filenames = []
    for name in raw_names:
        if name not in seen:
            seen.add(name)
            filenames.append(name)

    if not filenames:
        fail(
            "GitHub 目录页中没有找到任何文件链接。",
            source=TREE_URL,
        )

    return filenames


def _version_sort_key(filename: str) -> tuple:
    """生成版本排序键，按 (数字部分, 字母后缀) 排序。"""
    match = VERSION_ZIP_PATTERN.match(filename)
    if match:
        return (int(match.group(2)), match.group(3) or "")
    return (0, filename)


def _normalize_freegate_version(version_code: str) -> str:
    """把自由门文件名版本转成 exe 可比较版本。

    GitHub 文件名是 fg805p.zip，但 exe 版本资源显示为 8.0.5.0。
    这里把 805 映射成 8.0.5.0，便于和本地 exe 当前版本比较。
    """
    match = re.search(r"(\d+)", version_code or "")
    if not match:
        return version_code
    digits = match.group(1)
    if len(digits) == 3:
        return f"{digits[0]}.{digits[1]}.{digits[2]}.0"
    return ".".join(digits)


def find_latest_zip(filenames: List[str]) -> Dict[str, str]:
    """从文件名列表中找到最新版本的 .zip 文件。

    只匹配含数字的版本文件名（如 fg804p.zip、fg805p.zip），
    排除 fgp.zip、u.zip 等非版本文件。
    """
    candidates: List[Dict[str, str]] = []
    for name in filenames:
        match = VERSION_ZIP_PATTERN.match(name)
        if not match:
            continue
        version_code = (match.group(1) or "") + match.group(2) + (match.group(3) or "")
        candidates.append({
            "version": _normalize_freegate_version(version_code),
            "version_code": version_code,
            "filename": name,
            "url": f"{DOWNLOAD_HOST}/{name}",
        })

    if not candidates:
        fail(
            "没有在 freegate-release/website 的 gh-pages/files/ 中找到版本 zip 文件。",
            source=TREE_URL,
        )

    # 按版本排序：先数字再字母后缀（805p > 804p > 804）
    candidates.sort(key=lambda c: _version_sort_key(c["filename"]))
    return candidates[-1]


def main() -> None:
    """脚本入口：查询 GitHub 目录页、找到最新 zip、输出 JSON。

    支持 --arch 参数指定架构（x64/x86），不传则默认 x86（自由门官方只有 32 位）。
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    req_arch = args.arch or "x86"

    filenames = fetch_filenames()
    download = find_latest_zip(filenames)
    notes = (
        "自由门通过 GitHub gh-pages 发布；本脚本列出 files/ 目录并选最新 zip。"
        f"发布文件版本为 {download.get('version_code', download['version'])}，"
        f"已转换为 exe 可比较版本 {download['version']}。下载后需要解压得到 exe。"
    )
    if req_arch != "x86":
        notes += f" 注意：你选择了 {req_arch}，但自由门官方只有 32 位版本，已下载 32 位版本。"
    output_json(
        {
            "success": True,
            "name": SOFTWARE_NAME,
            "version": download["version"],
            "url": download["url"],
            "filename": download["filename"],
            "architecture": "x86",
            "source": RELEASE_PAGE,
            "notes": notes,
        }
    )


if __name__ == "__main__":
    main()
