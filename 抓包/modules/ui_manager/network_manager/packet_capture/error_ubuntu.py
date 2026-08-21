__all__ = [
    'PCErrorCodes',
    'ErrorTranslate'
]

import os
import re
import typing

from mlib.shell_exec import ShellExec
from modules.ui_manager.network_manager.packet_capture.joblib.context import PCContext
from modules.ui_manager.network_manager.packet_capture.joblib.error import *
from modules.ui_manager.network_manager.packet_capture.joblib.error import UbuntuVersion


class PmkidVersion(AbstractPmkidVersion):
    pass


def apt_installed(package):
    result = ShellExec.exec(f'apt list -i {package}')
    return re.search(fr"\b{package}\b", result[1]) is not None


def check_pmkid_package(package_dirs):
    installed = ["aircrack-ng"]
    ps = ["hcxdumptool", 'hcxtools', ]

    for i in installed:
        if not apt_installed(i):
            ps.append(i)

    return check_packages(ps, package_dirs)


def check_pmkid_install(context):
    return bool(PmkidVersion.hcxdumptool() and
                UbuntuVersion.aircrack_ng() and
                UbuntuVersion.hcxpcapngtool())


def packet_capture_environmental_check(context: PCContext) -> typing.List[PCErrorCodes]:
    """
    检查抓包环境是否正常
    :param context: 当前抓包上下文
    :return: 包含转包环境错误代码的flags标志
    :rtype: PCErrorCodes
    """
    error_codes = []
    interface: str = context.interface
    _, iwc, _ = ShellExec.exec('iwconfig 2>/dev/null')
    if not interface or iwc.find(interface) == -1:
        # 网卡没有插入
        error_codes.append(PCErrorCodes.PublicNoInterface)
    if not os.path.exists(context.save_dir):
        # 保存目录不存在
        error_codes.append(PCErrorCodes.PublicNoSaveDirectory)
    if not check_pmkid_install(context):
        # Pmkid以来安装不完整或未安装
        error_codes.append(PCErrorCodes.PublicNoPmkid)

    return error_codes
