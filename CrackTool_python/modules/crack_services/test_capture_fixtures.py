"""合成导入夹具；仅保留导入去重回归仍需使用的数据构造。"""

import struct

from .test_input_regressions import synthetic_capture

AP = bytes.fromhex("021122334455")

AP2 = bytes.fromhex("021122334466")

def beacon(ap=AP, ssid=None):
    """构造管理帧，SSID 默认与独立密码学夹具一致。"""
    if ssid is None:
        ssid = synthetic_capture()[2]
    return b"\x80\0\0\0" + bytes([255]) * 6 + ap + ap + bytes(14) + bytes((0, len(ssid))) + ssid

def packets(two=True, hidden=False):
    """两网络同 SSID、不同 BSSID，混合顺序用于拆分真实性测试。"""
    frames = synthetic_capture()[1]
    first = [beacon(ssid=b"" if hidden else None), *frames]
    return [item for pair in zip(first, [frame.replace(AP, AP2) for frame in first]) for item in pair] if two else first

def classic(frames, endian="<", nano=False):
    """具有非零精确时间戳的 PCAP。"""
    magic = 0xa1b23c4d if nano else 0xa1b2c3d4
    header = struct.pack(endian + "IHHIIII", magic, 2, 4, 0, 0, 65535, 105)
    return header + b"".join(struct.pack(endian + "IIII", 123, i + 17, len(f), len(f)) + f for i, f in enumerate(frames))
