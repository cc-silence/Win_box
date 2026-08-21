__all__ = [
    'MutexContextManager',
    'ReportType',
    'PCMessageBase',
    'Context',
    'PCContext',
]

import os
import enum
import threading
import contextlib
from abc import abstractmethod

from PySide6.QtCore import QMutex

from modules.configs.network_manager import NetworkManagerConfig
from modules.ui_manager.network_manager.packet_capture.public.work_dir import WorkDirFactory, AbstractWorkDir


class MutexContextManager:
    def __init__(self, *args, **kwargs):
        self.__mutex = QMutex()  # 上下文互斥锁

    # Mutex
    def __enter__(self):
        self.acquire()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()

    def acquire(self):
        self.__mutex.lock()

    def release(self):
        self.__mutex.unlock()


class ReportType(enum.IntEnum):
    Info = enum.auto()
    Warning = enum.auto()
    Error = enum.auto()


class PCMessageBase(MutexContextManager):
    class TextColor:
        black = "#0c0c0c"
        red = "#c50f1f"
        green = "#13a10e"
        yellow = "#c19c00"
        blue = "#0037da"
        purple = "#881798"
        cyan = "#3a96dd"
        white = "#cccccc"
        brightBlack = "#767676"
        brightRed = "#e74856"
        brightGreen = "#16c60c"
        brightYellow = "#f9f1a5"
        brightBlue = "#3b78ff"
        brightPurple = "#b4009e"
        brightCyan = "#61d6d6"
        brightWhite = "#f2f2f2"
        background = "#0c0c0c"
        foreground = "#cccccc"

    class MessageType(enum.IntEnum):
        Text = enum.auto()  # 文本
        Info = enum.auto()  # 信息字符串
        Warning = enum.auto()  # 警告字符串
        Error = enum.auto()  # 错误信息字符串

        # Control
        # msg = PCControlCodes
        # send_message(msg, Control)
        Control = enum.auto()  # 用于控制作业的代码

        # Report
        # msg = dict(
        #   type=ReportType,
        #   msg=msg
        # )
        # send_message(msg, Report)
        Report = enum.auto()  # 报告

        # ErrorCodes
        # msg = [code, ...]
        # send_message(msg, ErrorCodes)
        ErrorCodes = enum.auto()  # 包含多个错误的错误代码列表

        # ProgressBar
        # msg = dict
        #   type=Flag,
        #   data=data
        # )
        # send_message(msg, ProgressBar)
        ProgressBar = enum.auto()  # 进度条消息

        # UpdateInterface
        # msg = dict(
        #     type=Flag,
        #     data=data
        # )
        #  send_message(msg, UpdateInterface)
        UpdateInterface = enum.auto()  # 用于更新wifi树的信号

        Running = enum.auto()  # 该信号仅表示作作业开始运行，并不是运行命令
        Stop = enum.auto()  # 该信号仅表示作业完成了，并不是停止信号
        JobStart = enum.auto()
        JobStop = enum.auto()
        PoolStart = enum.auto()
        PoolStop = enum.auto()

    Text = MessageType.Text
    Info = MessageType.Info
    Warning = MessageType.Warning
    Error = MessageType.Error
    Control = MessageType.Control
    Report = MessageType.Report
    ErrorCodes = MessageType.ErrorCodes
    ProgressBar = MessageType.ProgressBar
    UpdateInterface = MessageType.UpdateInterface
    Running = MessageType.Running
    Stop = MessageType.Stop
    JobStart = MessageType.JobStart
    JobStop = MessageType.JobStop
    PoolStart = MessageType.PoolStart
    PoolStop = MessageType.PoolStop

    @abstractmethod
    def send_message(self, msg, msg_type: MessageType):
        with self:
            pass

    def report(self, type, msg):
        msg = {'type': type, 'msg': msg}
        self.send_message(msg, self.Report)

    def control(self, msg):
        self.send_message(msg, self.Control)

    def note(self, note):
        self.text(note, '#448aff')

    def abstract(self, abstract):
        self.text(abstract, '#00b0ff')

    def info(self, info):
        self.text(info, '#00b8d4')

    def tip(self, tip):
        self.text(tip, '#00bfa5')

    def success(self, success):
        self.text(success, '#00c853')

    def question(self, question):
        self.text(question, '#64dd17')

    def warning(self, warning):
        self.text(warning, '#ff9100')

    def error(self, error):
        self.text(error, '#ff5252')

    def danger(self, danger):
        self.text(danger, '#ff1744')

    def bug(self, bug):
        self.text(bug, '#f50057')

    def example(self, example):
        self.text(example, '#7c4dff')

    def quote(self, quote):
        self.text(quote, '#9e9e9e')

    def text(self, text: str, color=TextColor.foreground):
        if '</font>' not in text:
            text = f'<font style="color: {color};">{text}</font>'
        self.send_message(text, PCMessageBase.Text)


class Context(MutexContextManager):
    class PCStatus(enum.IntEnum):
        Running = enum.auto()
        Stop = enum.auto()
        WaitStop = enum.auto()

        def is_running(self):
            return self == self.Running

    def __init__(self):
        super().__init__()
        from .job import Job
        self.terminate = False  # 终止整个作业，这只是一个信号，用于pool管理的作业，并不会杀死作业
        self.name = None
        self.errors = []
        self.jobs: list[Job] = []  # 作业
        self.lt_jobs: list[Job] = []  # 长期作业
        self._message = PCMessageBase()
        self._prev_message = None
        self.status = self.PCStatus.Stop  # 当前任务状态
        self.stopping = threading.Event()  # 用于等待任务结束

    @property
    def message(self):
        return self._message

    @message.setter
    def message(self, message):
        self._prev_message = self._message
        self._message = message

    def send_message(self, msg, msg_type):
        self.message.send_message(msg, msg_type)

    def report(self, type, msg):
        self.message.report(type, msg)

    def control(self, msg):
        self.message.control(msg)

    def note(self, note):
        self.message.note(note)

    def abstract(self, abstract):
        self.message.abstract(abstract)

    def info(self, info):
        self.message.info(info)

    def tip(self, tip):
        self.message.tip(tip)

    def success(self, success):
        self.message.success(success)

    def question(self, question):
        self.message.question(question)

    def warning(self, warning):
        self.message.warning(warning)

    def error(self, error):
        self.message.error(error)

    def danger(self, danger):
        self.message.danger(danger)

    def bug(self, bug):
        self.message.bug(bug)

    def example(self, example):
        self.message.example(example)

    def quote(self, quote):
        self.message.quote(quote)

    def text(self, text, color=PCMessageBase.TextColor.foreground):
        self.message.text(text, color)

    def append_job(self, job):
        if job not in self.jobs:
            self.jobs.append(job)
        else:
            raise RuntimeError(f"作业：{job.name} 已经存在")

    def remove_job(self, job):
        if job in self.jobs:
            self.jobs.remove(job)

    def find_jobs(self, name, job_type=None):
        from .job import Job
        if job_type is None:
            job_type = Job.JobTypes.LJob
        jobs = []
        if isinstance(name, Job):
            name = name.name

        for job in self.jobs:
            if job.name == name and job.type & job_type:
                jobs.append(job)
        return jobs

    @contextlib.contextmanager
    def job_control(self, job, exist=False):
        """
        作业控制
        :param job: Job Instance
        :return:
        """
        if exist and job not in self.jobs:
            return
        try:

            with job:
                job.status = job.JobStatus.Running
                job.stopping.clear()

            if self.status == self.PCStatus.Stop:
                with self:
                    self.status = Context.PCStatus.Running
                self.stopping.clear()
                self.send_message(self.name, self.message.Running)
            with self:
                if job not in self.jobs:
                    self.jobs.append(job)
            yield
        finally:
            with job:
                job.status = job.JobStatus.Stop
                job.stopping.set()

            # 移除已经停止的作业
            with self:
                if job in self.jobs:
                    self.jobs.remove(job)

            # 检测所有作业是否已经停止
            is_stop = True
            for job_ in self.jobs:
                if job_.status != job_.JobStatus.Stop:
                    is_stop = False
                    break

            if self.status != self.PCStatus.Stop and is_stop:
                with self:
                    self.status = Context.PCStatus.Stop
                self.stopping.set()
                self.send_message(self.name, self.message.Stop)
                with self:
                    self.name = None

    def stop(self):
        if self.status == self.PCStatus.Stop:
            return
        if self.status != self.PCStatus.WaitStop:
            jobs = self.jobs[:]

            for job in jobs:
                if job.status == job.JobStatus.Stop:
                    try:
                        with self:
                            self.jobs.remove(job)
                    except Exception:
                        pass
            for job in self.jobs:
                job.stop()
            with self:
                self.status = self.PCStatus.WaitStop

    def wait(self, timeout: float = None):
        """
        等待任务结束
        :param timeout: 超时时间 单位为秒
        :type timeout: float
        :return:
        """
        if self.status == self.PCStatus.WaitStop:
            self.stopping.wait(timeout)

    def update(self):
        if not self.jobs and self.status != self.PCStatus.Stop:
            with self:
                self.status = self.PCStatus.Stop
            self.send_message(self.name, self.message.Stop)

    def clear(self):
        self.stop()
        self.wait()
        self.jobs.clear()


class PCContext(Context):

    def __init__(self, config: NetworkManagerConfig):
        super().__init__()
        self.config = config
        self._wifi_table = {}  # 当前wifi表
        self._work_dir = None

    @property
    def fs_type(self):
        return WorkDirFactory.FS

    @property
    def wifi_table(self):
        return self._wifi_table

    @property
    @abstractmethod
    def interface(self):
        raise NotImplementedError

    @interface.setter
    @abstractmethod
    def interface(self, value):
        raise NotImplementedError

    @property
    @abstractmethod
    def scan_time(self):
        """扫描时间"""
        raise NotImplementedError

    @scan_time.setter
    @abstractmethod
    def scan_time(self, value):
        raise NotImplementedError

    @property
    def work_dir(self) -> AbstractWorkDir:
        return self._work_dir

    @work_dir.setter
    def work_dir(self, value):
        self._work_dir = value

    @property
    @abstractmethod
    def local_work_dir(self):
        raise NotImplementedError

    @local_work_dir.setter
    @abstractmethod
    def local_work_dir(self, value):
        raise NotImplementedError

    @property
    @abstractmethod
    def remote_work_dir(self):
        raise NotImplementedError

    @remote_work_dir.setter
    @abstractmethod
    def remote_work_dir(self, value):
        raise NotImplementedError

    @property
    @abstractmethod
    def save_dir(self):
        raise NotImplementedError

    @save_dir.setter
    @abstractmethod
    def save_dir(self, value):
        raise NotImplementedError

    @property
    @abstractmethod
    def interval(self):
        """界面刷新间隔时间"""
        raise NotImplementedError

    @interval.setter
    @abstractmethod
    def interval(self, value):
        raise NotImplementedError

    @property
    @abstractmethod
    def auto_finish(self):
        """自动结束时间"""
        raise NotImplementedError

    @auto_finish.setter
    @abstractmethod
    def auto_finish(self, value):
        raise NotImplementedError

    @property
    @abstractmethod
    def auto_open_dir(self):
        """自动结束时间"""
        raise NotImplementedError

    @auto_open_dir.setter
    @abstractmethod
    def auto_open_dir(self, value):
        raise NotImplementedError

    @property
    @abstractmethod
    def page_index(self):
        """当前视图索引"""
        raise NotImplementedError

    @page_index.setter
    @abstractmethod
    def page_index(self, value):
        raise NotImplementedError

    @property
    @abstractmethod
    def install_package_dir(self):
        """当前视图索引"""
        raise NotImplementedError

    @install_package_dir.setter
    @abstractmethod
    def install_package_dir(self, value):
        raise NotImplementedError

    @abstractmethod
    def create_work_dir(self):
        raise NotImplementedError
