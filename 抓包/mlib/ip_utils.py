import re
import IPy

import ipaddress  # 1. 替换 IPy 为标准库 ipaddress


def ip_ver(address: str) -> int:
    """
    返回输入IP版本
    :param address: IPv4 or IPv6 地址字符串
    :return:
    """
    address = re.sub("%.+$", '', address)
    try:
        v = IPy.IP(address).version()
        return v
    except:
        return 0

# 试图代替上面那个版本，只是还没测试过
def ip_ver2(address: str) -> int:
    """
    返回输入IP版本 (使用标准库 ipaddress)
    :param address: IPv4 or IPv6 地址字符串
    :return:
    """
    # 2. 这行保留，用于处理IPv6的 scope ID (例如: fe80::1%eth0)
    address = re.sub("%.+$", '', address)

    try:
        ip_obj = ipaddress.ip_address(address)
        return ip_obj.version
    except ValueError:
        return 0