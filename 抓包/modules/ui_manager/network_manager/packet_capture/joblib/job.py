__all__ = [
    'JobTypes',
    'JobThread',
    'Job',
    'JobPool',
]

import enum
import time
import traceback
import typing
from abc import abstractmethod

from enum import IntEnum, IntFlag, auto
import threading

from PySide6.QtCore import QObject, QThread, Signal, QMutex

from mlib.loginfo import get_logger_safe
from modules.ui_manager.network_manager.packet_capture.joblib.context import PCContext, PCMessageBase

LOG = get_logger_safe("job")


class JobTypes(IntFlag):
    HJob = auto()  # H代表高的长的，也就是长期运行的作业
    LJob = auto()  # L代表低的短的，也就是短期运行的作业


class JobThread(QThread):
    def __init__(self, context, job, exist=False, parent=None):
        super(JobThread, self).__init__(parent)
        self.context = context
        self.job = job
        self.message = job.message  # 重要消息使用储存的消息对象
        self.exist = exist

    def run(self):
        self.message.send_message(self.job, PCMessageBase.JobStart)
        try:
            with self.context.job_control(self.job, self.exist):
                try:
                    self.job.init(self)
                except Exception:
                    LOG.error(traceback.format_exc())
                try:
                    self.job.job()  # 核心逻辑，执行job方法
                except Exception:
                    LOG.error(traceback.format_exc())
                try:
                    self.job.clean()
                except Exception:
                    LOG.error(traceback.format_exc())
        except RuntimeError:
            pass
        self.message.send_message(self.job, PCMessageBase.JobStop)


class Job(QObject):
    """
    基于JobPool工作池的每一个任务，每一个想进入任务池的人物都必须继承自这个类
    """
    JobTypes = JobTypes

    class JobStatus(IntEnum):
        Running = auto()
        Stop = auto()
        WaitStop = auto()

        def is_running(self):
            return self == self.Running

    finished = Signal()

    name: str = 'Job'
    status: JobStatus
    type: JobTypes

    def __init__(self, context: PCContext, *, job_type=JobTypes.LJob, parent=None, custom_data: typing.Any = None,
                 message=None):
        super(Job, self).__init__(parent)
        self._context = context
        self._job_thread = None
        self._custom_data: typing.Any = custom_data
        self._type = job_type
        self._mutex = QMutex()
        self._message = message  # 重要消息使用储存的消息对象
        self._stopping = threading.Event()
        self._status = self.JobStatus.Stop
        self.temps = []

    @property
    def type(self):
        return self._type

    def is_running(self):
        return self.status in (self.JobStatus.Running, self.JobStatus.WaitStop)

    @property
    def context(self):
        return self._context

    @property
    def message(self):
        if self._message is None:
            self._message = self.context.message
        return self._message

    @property
    def custom_data(self):
        return self._custom_data

    @property
    def stopping(self):
        return self._stopping

    @property
    def status(self):
        return self._status

    @status.setter
    def status(self, value):
        self._status = value

    def init(self, job_thread):
        self.temps.clear()

    @abstractmethod
    def job(self):
        raise NotImplementedError

    def clear_message(self):
        self._message = None

    def clean(self):
        pass

    def start(self, exist=False):
        """
        开始运行该作业
        :param exist: 作业必须提前已经存在在context中
        :return:
        """
        self.stopping.clear()
        self._job_thread = JobThread(self.context, self, exist)
        self._job_thread.setTerminationEnabled(True)
        self._job_thread.finished.connect(self.finished.emit)
        self._job_thread.start()

    def stop(self):
        if self.status != self.JobStatus.Stop:
            with self:
                self.status = self.JobStatus.WaitStop

    def wait(self, timeout: float = None):
        """
        等待任务结束
        :param timeout: 超时时间 单位为秒
        :type timeout: float
        :return:
        """
        if self.status != self.JobStatus.Stop:
            self.stopping.wait(timeout)

    def wait_status(self, status, timeout: float = None):
        start = time.time()

        while (self.status != status and
               ((timeout is not None and (time.time() - start) < timeout) or timeout is None)):
            time.sleep(0.1)

    def terminate(self):
        if self._job_thread and self._job_thread.isRunning():
            self.stop()
            self._job_thread.terminate()

    # Mutex
    def __enter__(self):
        self.acquire()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()

    def acquire(self):
        self._mutex.lock()

    def release(self):
        self._mutex.unlock()


class QuickJob(Job):
    name = "QuickJob"

    def __init__(self, function, context, *, name="QuickJob", parent=None, custom_data=None, message=None,
                 attributes=None):
        super(QuickJob, self).__init__(context, parent=parent, custom_data=custom_data, message=message)
        self.name = name
        self._job = function
        if attributes:
            for attr, value in attributes.items():
                if hasattr(self, attr):
                    raise AttributeError(f"{self.name} property {attr} is exist")
                else:
                    setattr(self, attr, value)

    def job(self):
        self._job(self)


class JobPoolAction:
    @abstractmethod
    def __call__(self, job_pool):
        pass


class JobAction(JobPoolAction):
    def __init__(self, job):
        self.job = job

    @abstractmethod
    def __call__(self, job_pool):
        self.job.start()
        self.job.wait()


class FunctionAction(JobPoolAction):
    def __init__(self, function):
        self.function = function

    def __call__(self, job_pool):
        self.function(job_pool)


class JobPool(QObject):
    """
    JobPool 工作池，用于管理多个工作的运行，注意这不是负载均衡的，开发者对这方面没有了解，所以也不能保证其负载均衡
    使用方法：
    job_pool = JobPool(context,max_job=1)
    job_pool.jobs.append(job1)
    job_pool.jobs.append(job2)
    job_pool.start()
    """
    finished = Signal()

    class JPStatus(enum.IntEnum):
        Running = auto()
        Stop = auto()
        WaitStop = auto()

    name: str
    status: JPStatus

    def __init__(self, context: PCContext, max_job=1, parent=None):
        super(JobPool, self).__init__(parent)
        self.context = context
        self.__name = None
        self._max_job = max_job  # 最大的任务数量
        self._init_action = None  # 初始化的时候执行的任务
        self.jobs = []  # 未运行时所有的任务 这里就是pool中所有的任务
        self._clean_action = None  # 停止的时候执行的任务
        self.status = self.JPStatus.Stop  # 运行状态
        self.token = threading.Event()
        self.token.set()

        self._run_count = 0  # 运行中的任务数量
        self._job_index = 0  # 指向下一个要执行的任务
        self._job_count = 0  # 任务数量
        self._run_jobs: typing.List[Job] = []  # 当前正在运行的任务
        self._message = None  # 用于防止上下文消息对象切换导致消息无法传递的问题

    @property
    def name(self):
        return self.__name

    @name.setter
    def name(self, name):
        self.__name = name

    @property
    def message(self):
        if self._message is None:
            self._message = self.context.message
        return self._message

    @property
    def max_job(self):
        return self._max_job

    @max_job.setter
    def max_job(self, value: int):
        if isinstance(value, int):
            self.max_job = max(1, value)
        else:
            class_name = self.__class__.__name__
            name = value.__class__.__name__
            raise TypeError(f'{class_name}.max_job 需要一个int类型的数值而不是：{name}类型的数据')

    @property
    def is_running(self):
        return self.status == self.JPStatus.Running

    def clear_message(self):
        self._message = None

    def add_job(self, job):
        self.jobs.append(job)

    def set_init(self, action):
        assert isinstance(action, JobPoolAction) or action is None
        self._init_action = action

    def set_clean(self, action):
        assert isinstance(action, JobPoolAction) or action is None
        self._clean_action = action

    def reset(self):
        self._run_jobs.clear()
        self._run_count = 0
        self._job_index = 0
        self._job_count = 0

    def start(self):
        if self._init_action:  # 执行初始化动作
            self._init_action(self)
        self.status = self.JPStatus.Running
        self.context.clear()
        self.clear_message()
        self._job_count = len(self.jobs)
        for job in self.jobs:
            try:
                self.context.append_job(job)
            except RuntimeError:
                pass

        self.message.send_message(self, PCMessageBase.PoolStart)

        self._dispatching_jobs()

    def stop(self):
        if self.status != self.JPStatus.Stop:
            self.status = self.JPStatus.WaitStop
            for job in self.jobs:
                job.stop()
                try:
                    self.context.remove_job(job)
                except Exception:
                    pass

    def wait(self, timeout: float = None):
        """
        等待任务结束,注意必须调用stop函数，不然不会阻塞
        :param timeout: 超时时间 单位为秒
        :type timeout: float
        :return:
        # """

        if self.status != self.JPStatus.Stop:
            start_time = time.time()
            for job in self.jobs:
                job.wait(timeout)
                if timeout is not None:
                    timeout = max(timeout - (time.time() - start_time), 0)

    def terminate(self):
        if self.status != self.JPStatus.Stop:
            for job in self.jobs:
                job.stop()
                job.terminate()
                try:
                    self.context.remove_job(job)
                except Exception:
                    pass
            self.context.update()
            self.status = self.JPStatus.Stop
            self.reset()

    def _dispatching_jobs(self):
        while (self._run_count < self._max_job) and (self._job_index < self._job_count):
            if self.status != self.JPStatus.Running:
                break
            job = self.jobs[self._job_index]
            try:
                job.finished.disconnect(None)
            except Exception as e:
                pass
            self._run_count += 1
            self._job_index += 1
            self._run_jobs.append(job)

            job.finished.connect(self._on_finished)
            job.start(True)

    def _on_finished(self):
        self.token.wait()  # 确保作业分配同一时刻只有一个
        self.token.clear()
        try:
            self._run_count -= 1

            count = len(self._run_jobs)
            for i in reversed(range(count)):
                if self._run_jobs[i].status == Job.JobStatus.Stop:
                    self._run_jobs.remove(self._run_jobs[i])

            # 终止所有任务
            if self.context.terminate:
                self.stop()
                self.wait()
            else:
                self._dispatching_jobs()

            if not self._run_jobs and self.status != self.JPStatus.Stop:
                if self._clean_action:  # 执行清理动作
                    try:
                        self._clean_action(self)
                    except Exception as e:
                        LOG.error('JopPool.clean_action',exc_info=e)
                self.context.terminate = False
                self.reset()
                self.status = self.JPStatus.Stop
                self.finished.emit()
                self.message.send_message(self, PCMessageBase.PoolStop)
        finally:
            self.token.set()
