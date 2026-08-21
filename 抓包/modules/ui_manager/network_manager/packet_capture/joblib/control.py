__all__ = [
    'PCControlCodes'
]

from enum import IntEnum, IntFlag, auto


class PCControlCodes(IntFlag):
    StopAllJob = auto()
