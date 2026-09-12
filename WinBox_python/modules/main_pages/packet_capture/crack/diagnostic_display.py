"""Hashcat 设置信息窗的显示过滤；不修改服务消息或日志。"""

import re


_WSL_GUIDANCE = re.compile(
    r"^[ \t]*If you are using WSL2 you can use CUDA instead of OpenCL\.[ \t]*\r?\n"
    r"[ \t]*Users must not install any NVIDIA GPU Linux driver within WSL 2[ \t]*\r?\n"
    r"[ \t]*For all details: https://docs\.nvidia\.com/cuda/wsl-user-guide/index\.html[ \t]*\r?\n"
    r"(?:[ \t]*\r?\n)*"
    r"[ \t]*TLDR; go to https://developer\.nvidia\.com/cuda-downloads and follow this path:[ \t]*\r?\n"
    r"[ \t]*Linux -> Architecture -> Distribution -> Version -> deb \(local\)[ \t]*\r?\n"
    r"[ \t]*Follow the installation Instructions on the website\.[ \t]*(?:\r?\n|$)",
    re.MULTILINE,
)


def format_settings_diagnostic(text):
    """仅移除完整已知 WSL 安装段，保留段外诊断及原换行。"""
    display, count = _WSL_GUIDANCE.subn("", text)
    if count:
        display = re.sub(r"^(?:原始诊断|探测原文)：(?=\r?$)", "诊断信息：", display, count=1, flags=re.MULTILINE)
    return display
