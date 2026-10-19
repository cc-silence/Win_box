"""\u53d1\u5e03\u51ed\u636e\u4ec5\u4fdd\u5b58\u5728 Windows \u51ed\u636e\u7ba1\u7406\u5668\uff0c\u4e0d\u5199\u5165\u9879\u76ee\u6216\u65e5\u5fd7\u3002"""
import ctypes
import os
from ctypes import wintypes

NAMES = ("CLOUDFLARE_ACCOUNT_ID", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
         "CLOUDFLARE_API_TOKEN", "ED25519_PRIVATE_KEY")
PREFIX = "WinBox/Publisher/"


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(wintypes.BYTE)), ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
    ]


def _api(name):
    if os.name != "nt" or name not in NAMES:
        raise ValueError("WinBox publisher credentials require Windows and a supported name")
    api = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                             ctypes.POINTER(ctypes.POINTER(_Credential))]
    api.CredReadW.restype = wintypes.BOOL
    api.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
    api.CredWriteW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def read_credential(name):
    """\u8bfb\u53d6\u5f53\u524d Windows \u7528\u6237\u7684\u53d1\u5e03\u51ed\u636e\uff1b\u4e0d\u5b58\u5728\u65f6\u8fd4\u56de\u7a7a\u503c\u3002"""
    api = _api(name)
    pointer = ctypes.POINTER(_Credential)()
    if not api.CredReadW(PREFIX + name, 1, 0, ctypes.byref(pointer)):
        code = ctypes.get_last_error()
        if code == 1168:
            return ""
        raise ctypes.WinError(code)
    try:
        return ctypes.string_at(pointer.contents.CredentialBlob,
                                pointer.contents.CredentialBlobSize).decode("utf-8")
    finally:
        api.CredFree(pointer)


def save_credential(name, value):
    """\u4fdd\u5b58\u5230\u7cfb\u7edf\u51ed\u636e\u5e93\uff0c\u5e76\u6e05\u9664\u4f20\u5165\u539f\u751f API \u7684\u4e34\u65f6\u7f13\u51b2\u3002"""
    api = _api(name)
    if not value or value != value.strip():
        raise ValueError("Empty or padded publisher credential")
    encoded = value.encode("utf-8")
    blob = (wintypes.BYTE * len(encoded)).from_buffer_copy(encoded)
    item = _Credential()
    item.Type, item.Persist = 1, 2
    item.TargetName, item.UserName = PREFIX + name, "WinBox Publisher"
    item.CredentialBlobSize = len(encoded)
    item.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(wintypes.BYTE))
    try:
        if not api.CredWriteW(ctypes.byref(item), 0):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        ctypes.memset(blob, 0, len(encoded))


def publisher_environment():
    """\u4ec5\u5411\u53d1\u5e03\u5b50\u8fdb\u7a0b\u63d0\u4f9b\u7f51\u7edc\u51ed\u636e\uff0c\u79c1\u94a5\u4e0d\u8fdb\u5165\u5b50\u8fdb\u7a0b\u73af\u5883\u3002"""
    result = os.environ.copy()
    for name in NAMES[:-1]:
        if not result.get(name):
            value = read_credential(name)
            if value:
                result[name] = value
    result["WRANGLER_SEND_METRICS"] = "false"
    return result
