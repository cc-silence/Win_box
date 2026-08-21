import typing
import ctypes

ESSID_T = typing.Union[typing.List[ctypes.c_uint8], typing.List[int]]  # _ctypes.Array not in py38


class hccapx_s(ctypes.Structure):
    _pack_ = 1
    signature: ctypes.c_uint32
    version: ctypes.c_uint32
    message_pair: ctypes.c_uint8
    essid_len: ctypes.c_uint8
    essid: typing.List[ctypes.c_uint8]  # 32
    keyver: ctypes.c_uint8
    keymic: typing.List[ctypes.c_uint8]  # 16
    mac_ap: typing.List[ctypes.c_uint8]  # 6
    nonce_ap: typing.List[ctypes.c_uint8]  # * 32)
    mac_sta: typing.List[ctypes.c_uint8]  # 6
    nonce_sta: typing.List[ctypes.c_uint8]  # 32
    eapol_len: ctypes.c_uint16
    eapol: typing.List[ctypes.c_uint8]  # 256
    _fields_ = [
        ('signature', ctypes.c_uint32),
        ('version', ctypes.c_uint32),
        ('message_pair', ctypes.c_uint8),
        ('essid_len', ctypes.c_uint8),
        ('essid', ctypes.c_uint8 * 32),
        ('keyver', ctypes.c_uint8),
        ('keymic', ctypes.c_uint8 * 16),
        ('mac_ap', ctypes.c_uint8 * 6),
        ('nonce_ap', ctypes.c_uint8 * 32),
        ('mac_sta', ctypes.c_uint8 * 6),
        ('nonce_sta', ctypes.c_uint8 * 32),
        ('eapol_len', ctypes.c_uint16),
        ('eapol', ctypes.c_uint8 * 256),
    ]


class PyHccapx:
    signature: int
    version: int
    message_pair: bytes
    essid_len: int
    essid: str  # 32
    keyver: int
    keymic: str  # 16
    mac_ap: str  # 6
    nonce_ap: str  # * 32)
    mac_sta: str  # 6
    nonce_sta: str  # 32
    eapol_len: int
    eapol: bytes  # 256

    @property
    def signature(self):
        return self.c_hccapx.signature

    @property
    def version(self):
        return self.c_hccapx.version

    @property
    def message_pair(self):
        return self.c_hccapx.message_pair

    @property
    def essid_len(self):
        return self.c_hccapx.essid_len

    @property
    def essid(self):
        essid = self._to_str(self.c_hccapx.essid, self.essid_len)
        return essid

    @property
    def keyver(self):
        return self.c_hccapx.keyver

    @property
    def keymic(self):
        return self.c_hccapx.keymic

    @property
    def mac_ap(self):
        return self._to_mac(self.c_hccapx.mac_ap)

    @property
    def nonce_ap(self):
        return self._to_bytes(self.c_hccapx.nonce_ap)

    @property
    def mac_sta(self):

        return self._to_mac(self.c_hccapx.mac_sta)

    @property
    def nonce_sta(self):
        return self._to_bytes(self.c_hccapx.nonce_sta)

    @property
    def eapol_len(self):
        return self.c_hccapx.eapol_len

    @property
    def eapol(self):
        return self._to_bytes(self.c_hccapx.eapol, self.eapol_len)

    @property
    def c_hccapx(self):
        return self.__c_hccapx

    @typing.overload
    def __init__(self, c_hccapx: hccapx_s):
        pass

    @typing.overload
    def __init__(self, c_hccapx: bytes):
        pass

    def __init__(self, c_hccapx):
        assert isinstance(c_hccapx, (hccapx_s, bytes)), "error c_hccapx must be [hccapx_s, bytes] types"
        if isinstance(c_hccapx, bytes):
            c_hccapx = hccapx_s.from_buffer_copy(c_hccapx)
        self.__c_hccapx = c_hccapx

    def _to_mac(self, data):
        return ':'.join(map(lambda i: bytes([i]).hex(), data)).upper()

    def _to_str(self, data, len_=-1):
        if len_ == -1:
            len_ = len(data)
        integer_array: ESSID_T = data[0:len_]
        bytes_array = bytes(integer_array)
        try:
            str_data = bytes_array.decode('utf8')
        except UnicodeDecodeError:
            str_data = bytes_array.decode('gbk')

        return str_data

    def _to_bytes(self, data, len_=-1):
        if len_ == -1:
            len_ = len(data)
        integer_array: ESSID_T = data[0:len_]
        bytes_data = bytes(integer_array)
        return bytes_data

    def to_bytes(self) -> bytes:
        buffer = ctypes.string_at(
            ctypes.addressof(self.__c_hccapx),
            ctypes.sizeof(hccapx_s)
        )
        return buffer


def open_hccapx(filepath) -> typing.List[PyHccapx]:
    hccapxs = []
    chunk_size = ctypes.sizeof(hccapx_s)
    with open(filepath, 'rb') as hccapx_file:
        while True:
            hccapx_bytes = hccapx_file.read(chunk_size)
            if len(hccapx_bytes) != chunk_size:
                break
            py_hccapx = PyHccapx(hccapx_bytes)
            hccapxs.append(py_hccapx)
    return hccapxs


def split_hccpax(hccapx_file):
    wifi_data = {}
    for hccapx in open_hccapx(hccapx_file):
        if hccapx.mac_ap not in wifi_data:
            wifi_data[hccapx.essid] = []
        wifi_data[hccapx.essid].append(hccapx.to_bytes())
    return wifi_data

def test_get_hccapx_essids(filepath) -> typing.List[str]:
    """
    获取hccapx文件中的所有essid名
    :param filepath: .hccapx文件路径
    :return: [essid, ...]
    :rtype: typing.List[str]
    """
    essids = []
    hccapxs = open_hccapx(filepath)
    for hccapx in hccapxs:
        essids.append(hccapx.essid)
    return essids
