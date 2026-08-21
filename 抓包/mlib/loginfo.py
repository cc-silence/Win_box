import faulthandler
import inspect
import os
import logging
import sys
import traceback
from contextlib import contextmanager

GlobalLoggerDict = {}


class LoggerLevel:
    DEBUG = logging.DEBUG
    INFO = logging.INFO
    WARNING = logging.WARNING
    ERROR = logging.ERROR
    CRITICAL = logging.CRITICAL

    def __new__(cls, *args, **kwargs):
        return cls


class LogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.name.startswith('chardet.'):
            return False
        return super().filter(record)


# def log_audit_hook(event, args):
#     print(event, "系统环境")
#     print(args, "系统参数")
#     if event == 'sys.excepthook':
#         msg = ''
#         print(args, "asdfsefsdfsadfasfe")
#         tb = args[3].tb_next
#         while tb and tb.tb_next:
#             tb = tb.tb_next
#         if tb:
#             fargs = []
#             vars = []
#             frame = tb.tb_frame
#             name = frame.f_code.co_name  # 函数名称
#             use_kwargs = bool(frame.f_code.co_flags & inspect.CO_VARKEYWORDS)  # 是否有关键字参数
#             fargcount = frame.f_code.co_argcount + (1 if use_kwargs else 0)  # 函数参数个数
#             varnames = frame.f_code.co_varnames  # 变量名称
#             locals_vars = frame.f_locals
#             if fargcount and varnames:
#                 if locals_vars and len(locals_vars) >= fargcount:
#                     for attr in varnames[:fargcount]:
#                         if attr in locals_vars:
#                             var = locals_vars[attr]
#                             fargs.append(f'{attr}={var}')
#                         else:
#                             fargs.append(attr)
#                 else:
#                     fargs.extend(varnames[:fargcount])
#             # 局部变量
#             if varnames:
#                 for attr in varnames[fargcount:]:
#                     if attr in locals_vars:
#                         var = locals_vars[attr]
#                         vars.append(f'{attr}={var}')
#                     else:
#                         vars.append(attr)
#
#             msg = f'Function: {name}({", ".join(fargs)}): Vars: {vars}\n'
#         # 'Traceback (most recent call last):\n' +
#         msg = msg + ''.join(traceback.format_exception(args[1], value=args[2], tb=args[3]))
#         Logs['sys.excepthook'].error(msg)
def log_audit_hook(event, *args):
    # print(event, "系统环境")
    # print(args, "系统参数")

    if event == 'sys.excepthook':
        try:
            # 确保 args[3] 是有效的 traceback 对象
            tb = args[3]
            if tb is not None and hasattr(tb, 'tb_next'):
                # 遍历 traceback 链
                while tb and tb.tb_next:
                    tb = tb.tb_next
                if tb:
                    fargs = []
                    vars = []
                    frame = tb.tb_frame
                    name = frame.f_code.co_name  # 函数名称
                    use_kwargs = bool(frame.f_code.co_flags & inspect.CO_VARKEYWORDS)  # 是否有关键字参数
                    fargcount = frame.f_code.co_argcount + (1 if use_kwargs else 0)  # 函数参数个数
                    varnames = frame.f_code.co_varnames  # 变量名称
                    locals_vars = frame.f_locals
                    if fargcount and varnames:
                        if locals_vars and len(locals_vars) >= fargcount:
                            for attr in varnames[:fargcount]:
                                if attr in locals_vars:
                                    var = locals_vars[attr]
                                    fargs.append(f'{attr}={var}')
                                else:
                                    fargs.append(attr)
                        else:
                            fargs.extend(varnames[:fargcount])
                    # 局部变量
                    if varnames:
                        for attr in varnames[fargcount:]:
                            if attr in locals_vars:
                                var = locals_vars[attr]
                                vars.append(f'{attr}={var}')
                            else:
                                vars.append(attr)

                    msg = f'Function: {name}({", ".join(fargs)}): Vars: {vars}\n'
                # 'Traceback (most recent call last):\n' +
                msg += ''.join(traceback.format_exception(args[1], value=args[2], tb=args[3]))
                # 假设 Logs 是预定义的日志记录器
                if 'sys.excepthook' in Logs:
                    Logs['sys.excepthook'].error(msg)
                else:
                    print("日志记录器未定义或无效")
            else:
                print("无效的 traceback 对象")
        except:
            print("无效的 traceback 对象")

def get_logger(name) -> logging.Logger:
    """
    获取已经创建的日志对象
    TODO: 现在还没有一个好的日志管理机制，日志对象的获取是通过对象的创建名称，
          这样软件内就会有大量的引用这些名称的字符串，但是这些字符串不是变量，
          如果修改一处其他地方也需要修改，这就需要用户不要忘记还有其他文件或模块引用了修改的日志名称
          如果可以使用下面的格式管理日志就会明确一些，修改变量是用户起码会看到原先引用的变量现在不存在了，
          执行时会报错，现在的解决方案时运行时如果某个日志尚未存在时就进行获取则抛出RuntimeError异常
    class LogManager:
    class modules:
        network_manager = None

    :param name:
    :return:
    """
    return get_logger_safe(name)


def get_logger_safe(name="logging",
                    level=LoggerLevel.INFO,
                    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'):
    logger = GlobalLoggerDict.get(name)
    if logger is None:
        logger = create_logger(name, level=level, format=format)
    return logger


def create_logger(name="logging",
                  level=LoggerLevel.INFO,
                  format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'):
    """初始化记录器"""

    logger = GlobalLoggerDict.get(name)
    if logger is None:
        logger = logging.getLogger(name)

    # logger_level = level
    # logger.setLevel(logger_level)

    # create console handler and set level to debug
    ch = logging.StreamHandler()
    # ch.setLevel(logger_level)

    # create formatter
    formatter = logging.Formatter(format)

    # add formatter to ch
    ch.setFormatter(formatter)

    # 控制只有一个，避免父类创建，多个子类实例化时产生多条
    for h in logger.handlers:
        logger.removeHandler(h)

    # add ch to logger
    logger.addHandler(ch)
    if name not in GlobalLoggerDict:
        GlobalLoggerDict[name] = logger
    return logger


def create_logfile(filename, log_dir):
    """
    返回给定名称 filename.number.log的临时文件目录文件
    :param filename:
    :return:
    """
    temp_dir = log_dir
    if not log_dir:
        if os.name == 'nt':
            temp_dir = os.getenv('temp')
            pass
        elif os.name == 'posix':
            temp_dir = '/tmp'
    number = 0
    while True:
        tempfile = os.path.join(temp_dir, f'{filename}.{number}.log')
        if not os.path.isfile(tempfile):
            break
        number += 1
    return tempfile


_traceback_file = None


def basic_config(log_dir, name, level, format, filemode='a'):
    """
    配置日志输出文件
    :param log_dir:
    :param name:
    :param level:
    :param format:
    :param filemode:
    :return:
    """
    global _traceback_file
    logfile = os.path.join(log_dir, f'{name}.log')
    if not os.path.exists(log_dir):
        os.makedirs(log_dir, exist_ok=True)
    # 日志配置
    logging.basicConfig(filename=logfile,
                        level=level,
                        format=format,
                        filemode=filemode)
    if _traceback_file is None:
        file_path = os.path.join(log_dir, f'{name}.traceback')

        _traceback_file = open(file_path, mode='a')
        faulthandler.enable(_traceback_file.fileno())
        faulthandler.dump_traceback(_traceback_file.fileno())
    return logfile


class _Logs:
    def __init__(self):
        sys.addaudithook(log_audit_hook)  # 添加审计钩子
        logging.root.setLevel(LoggerLevel.INFO)

    def __getattribute__(self, item) -> logging.Logger:
        return get_logger(item)

    def __getitem__(self, item) -> logging.Logger:
        return get_logger(item)


class LogInterface:
    @property
    def log(self) -> logging.Logger:
        return self._log

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        cls._log = get_logger(cls.__name__)


Logs = _Logs()

_log = Logs['log']


class Logger:
    _log = get_logger('log')

    @classmethod
    def debug(cls, msg, *args, **kwargs):
        cls._log.debug(msg, *args, **kwargs)

    @classmethod
    def info(cls, msg, *args, **kwargs):
        cls._log.info(msg, *args, **kwargs)

    @classmethod
    def warning(cls, msg, *args, **kwargs):
        cls._log.warning(msg, *args, **kwargs)

    @classmethod
    def error(cls, msg, *args, **kwargs):
        cls._log.error(msg, *args, **kwargs)

    @classmethod
    def critical(cls, msg, *args, **kwargs):
        cls._log.critical(msg, *args, **kwargs)


@contextmanager
def capture_error_log(log=None, suppress=False):
    """
    将错误捕获写入到日志文件
    :param log: 日志对象
    """
    if log is None:
        log = Logs.log
    try:
        yield
    except BaseException as e:
        error_text = traceback.format_exc()
        log.error(error_text)
        if suppress:
            return
        raise


@contextmanager
def error_log(log=None, suppress=False):
    """
    将错误捕获写入到日志文件
    :param log: 日志对象
    """
    if log is None:
        log = Logs.log
    try:
        yield
    except BaseException as e:
        error_text = traceback.format_exc()
        log.error(error_text)
        if suppress:
            return
        raise


def test_log():
    1 / 0
    with error_log(None, suppress=True):
        1 / 0
