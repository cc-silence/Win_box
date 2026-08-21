import os

from mlib.file_tool import unique_filename
from mlib.shell_exec import ShellExec


def pcapng_to_hccapx(pcapng, delete=False):
    dirpath, fullname = os.path.split(pcapng)
    name,ext = os.path.splitext(fullname)
    hccapx_file = unique_filename(dirpath, name, '.hccapx')

    ShellExec.sudo_exec(f"hcxpcapngtool --hccapx='{hccapx_file}' '{pcapng}'  >/dev/null 2>/dev/null")
    if os.path.exists(hccapx_file):
        if delete:
            # 删除原始的 dumpfile.pcapng
            ShellExec.sudo_exec(f"rm -f '{pcapng}'")
        return hccapx_file
    return ''
