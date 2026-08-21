"""BAT PowerShell 联网辅助检测。

主要作用：判断 BAT 脚本是否使用 PowerShell 联网 API，并定位系统 powershell.exe。

输入参数：`bat_needs_powershell_network()` 接收 BAT 文件路径。

返回值：返回布尔值或 powershell.exe 的绝对路径字符串。

副作用：只读取 BAT 文本、只检查文件存在，不修改防火墙、不启动 PowerShell。

注意：真正的临时防火墙放行仍由 `ScriptRunner` 调用 windows_firewall 服务完成。
"""

import os
import re
from pathlib import Path

from modules.platform_services.runtime import is_windows


def bat_needs_powershell_network(bat_path: str | Path) -> bool:
    """检查 BAT 文件中是否使用 PowerShell 联网 API。"""

    try:
        text = Path(str(bat_path)).read_text(encoding="utf-8", errors="replace")
    except Exception:
        try:
            text = Path(str(bat_path)).read_text(encoding="gbk", errors="replace")
        except Exception:
            return False

    ps_network_patterns = [
        r"Invoke-WebRequest",
        r"Invoke-RestMethod",
        r"System\.Net\.WebClient",
        r"\.DownloadString\b",
        r"\.DownloadFile\b",
        r"Start-BitsTransfer",
        r"Net\.WebRequest",
    ]
    for pattern in ps_network_patterns:
        if re.search(pattern, text, re.IGNORECASE):
            return True
    return False


def find_system_powershell() -> str | None:
    """查找系统 powershell.exe 路径。"""

    if not is_windows():
        return None
    candidate = Path(os.environ.get("SystemRoot", "C:\\Windows"))
    ps_path = candidate / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if ps_path.is_file():
        return str(ps_path.resolve())
    return None
