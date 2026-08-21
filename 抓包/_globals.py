from mlib.loginfo import LoggerLevel

# 日志显示级别

LOG_LEVEL = LoggerLevel.INFO
LOG_FORMAT = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
LOG_ENCODING = 'utf8'


class GlobalObject:
    __slots__ = ('__debug',)

    def __init__(self):
        self.__debug = False

    @property
    def debug(self):
        return self.__debug

    @debug.setter
    def debug(self, value):
        self.__debug = value


Global = GlobalObject()
