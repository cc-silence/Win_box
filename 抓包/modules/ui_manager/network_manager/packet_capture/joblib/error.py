__all__ = [
    'PCErrorCodes',
    'ErrorTranslate',
    'AbstractPmkidVersion',
    'check_packages',
]

import os
import re
from enum import IntFlag, auto

from mlib import ematch, get_app


# 抓包环境错误代码
class PCErrorCodes(IntFlag):
    # 公共错误
    PublicNoError = auto()  # 没有错误
    PublicNoPmkid = auto()  # Pmkid抓包环境不完整
    PublicNoTcpdump = auto()  # Tcpdump抓包环境不完整
    PublicNoReaver = auto()  # Reaver抓包环境不完整
    PublicNoWifiScan = auto()  # WifiScan环境不完整
    PublicNoInterface = auto()  # 没有网卡
    PublicNoSaveDirectory = auto()  # 没有保存目录
    PublicNoWeb = auto()  # 没有连接网络
    PublicDownloadFailed = auto()  # 下载失败
    PublicScanFailed = auto()  # 信号扫描失败
    PublicNFSAddFailed = auto()  # NFS共享添加失败
    PublicNFSMountFailed = auto()  # NFS共享挂载失败
    PublicGetLocalRouteIPError = auto()  # 获取本地由路由器分配的IP失败
    PublicGetRouteIPError = auto()  # 获取路由器IP失败
    # Ubuntu特有错误
    # UbuntuDriversError = auto()

    # Openwrt特有错误
    OpenwrtSSHNoLogin = auto()  # 尚未登录ssh客户端
    OpenwrtNotFoundRadio = auto()  # 没有找到天线
    OpenwrtSetMonitorFailed = auto()  # 没有找到天线

    @classmethod
    def errors(cls):
        flags = cls.PublicNoPmkid
        for name in dir(cls):
            if name == 'PublicNoError':
                continue
            if name.lower().startswith(('public', 'ubuntu', 'openwrt')):
                flags |= getattr(cls, name)
        return flags


class ErrorTranslate:
    errors_table = {
        PCErrorCodes.PublicNoPmkid: 'Pmkid抓包环境不完整,请检查抓包环境是否安装！',
        PCErrorCodes.PublicNoTcpdump: '常规抓包环境不完整,请检查抓包环境是否安装！',
        PCErrorCodes.PublicNoReaver: 'Reaver抓包环境不完整,请检查抓包环境是否安装！',
        PCErrorCodes.PublicNoWifiScan: '信号扫描环境不完整,请检查抓包环境是否安装！',
        PCErrorCodes.PublicNoInterface: '未检测到网卡插入，请插入网卡！',
        PCErrorCodes.PublicNoSaveDirectory: '尚未设置抓包保存目录，请先在设置中设置保存目录！',
        PCErrorCodes.PublicNoWeb: '断网，请连接网络后重试！',
        PCErrorCodes.PublicDownloadFailed: '下载失败！',
        PCErrorCodes.PublicScanFailed: '没有扫描出信号，可能时信号较弱或网卡工作异常，\n请尝试延长信号扫描时间或重新插拔网卡。',
        PCErrorCodes.PublicNFSAddFailed: '未能成功设置添加NFS文件共享！',
        PCErrorCodes.PublicNFSMountFailed: '未能成功挂载NFS文件共享！',
        PCErrorCodes.PublicGetLocalRouteIPError: '未能获取到本地路由器分配的IP，\n请检查网络开关中是否存在与路由器相同号段的由路由器分配的IP，\n如果没有请尝试重新插入路由器！',
        PCErrorCodes.PublicGetRouteIPError: '未能获取到路由器的IP地址，请尝试重新在设置中登录路由器！',
        PCErrorCodes.OpenwrtSSHNoLogin: '还没有使用ssh登录设备，请先在设置中设置登录账户、IP并点击登录',
        PCErrorCodes.OpenwrtNotFoundRadio: '没有找到指定抓包频段的天线设备，\n请确定设备是否支持指定的抓包频段。',
        PCErrorCodes.OpenwrtSetMonitorFailed: '网卡监听模式设置失败！\n请重启路由器后重启，\n若仍然无法解决请反馈软件日志给开发人员！',
    }

    @classmethod
    def translate(cls, error_code):
        return cls.errors_table.get(error_code)


class UbuntuVersion:
    @staticmethod
    def aircrack_ng(*args, **kwargs):
        aircrack_ng = os.popen("dpkg -l |grep 'ii  aircrack-ng' |awk '{print $3}'").read().rstrip(' \t\n')
        return aircrack_ng

    @staticmethod
    def hcxpcapngtool():
        app = get_app()
        bin_path = app.get_path('bin', 'hcxpcapngtool', is_file=True)
        return os.path.isfile(bin_path)

    @staticmethod
    def tshark(*args, **kwargs):
        tshark = os.popen("dpkg -l |grep 'ii  tshark' |awk '{print $3}'").read().rstrip(' \t\n')
        return tshark

    @staticmethod
    def hcxdumptool(*args, **kwargs):
        hcxdumptool = os.popen("hcxdumptool --version 2>/dev/null |awk '{print $2}'").read().rstrip(' \t\n')
        return hcxdumptool


class OpenwrtVersion:
    pass


class AbstractPmkidVersion:
    @staticmethod
    def hcxdumptool(*args, **kwargs):
        hcxdumptool = os.popen("hcxdumptool --version 2>/dev/null |awk '{print $2}'").read().rstrip(' \t\n')
        return hcxdumptool


def check_packages(package_names, package_dirs):
    packages = []
    if isinstance(package_dirs, str):
        package_dirs = [package_dirs]
    for package_dir in package_dirs:
        packages.extend(os.listdir(package_dir))
    if packages:
        names = ' '.join(packages)
        rule = ematch.translate(' '.join(package_names), ematch.I)
        res = ematch.ematch(rule, names)
        return res
    return False


def filtration_packages(package_names, package_dirs):
    """
    检测package_names中的包名称是否存在与package_dirs目录列表中，返回不存在的包
    :param package_names: [name, ...]
    :param package_dirs:  [dir, ...]
    :return: [not_found_name, ...]
    """
    packages = []
    if isinstance(package_dirs, str):
        package_dirs = [package_dirs]
    for package_dir in package_dirs:
        packages.extend(os.listdir(package_dir))
    if packages:

        names = ' '.join(packages)
        _packages = []
        for package_name in package_names:
            if not package_name in names:
                _packages.append(package_name)
        return _packages
    return package_names
