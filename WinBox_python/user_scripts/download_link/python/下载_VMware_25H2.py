"""获取固定 VMware Workstation 25H2u1 主安装包。

本脚本复用 ``下载_VMware.py`` 的网络与资源解析逻辑。固定版本使用镜像仓库的
``25H2`` Release，其中包含 25H2 和 25H2u1 两个 Windows 安装包；这里明确选择
25H2u1，避免未来 latest Release 改变后此下载项失去固定版本含义。
"""

from __future__ import annotations

import argparse

from 下载_VMware import build_download_result, fail, output_json


SOFTWARE_NAME = "VMware Workstation 25H2"
MAIN_RELEASE_TAG = "25H2"
FIXED_VERSION = "25H2u1"


def main() -> None:
    """检查架构参数并输出固定 25H2u1 的主安装包下载信息。

    返回值：无。副作用：访问 VMware 25H2 Release 并输出 JSON。
    仅支持 x64；x86 会输出明确失败结果。
    """

    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default=None)
    args = parser.parse_args()
    if (args.arch or "x64") not in ("x64", "x86"):
        fail(f"不支持的架构参数：{args.arch}")
    if args.arch == "x86":
        fail("VMware Workstation 仅提供 64 位版本。")
    payload = build_download_result(MAIN_RELEASE_TAG, FIXED_VERSION)
    payload["name"] = SOFTWARE_NAME
    payload["notes"] = "固定版 25H2u1。" + str(payload.get("notes", ""))
    output_json(payload)


if __name__ == "__main__":
    main()
