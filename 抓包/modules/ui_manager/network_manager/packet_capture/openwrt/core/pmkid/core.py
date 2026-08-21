__all__ = [
    'OpenwrtGlobalPacketCaptureJob',
    'OpenwrtFilterPacketCaptureJob',
]

import copy
import enum
import os
import select
import time

import paramiko

from mlib.shell_exec import ShellExec
from mlib.ssh_utils import SSHClientWarp
from modules.ui_manager.network_manager.packet_capture.core.pmkid_base import AbstractPmkidPacketCaptureJob
from modules.ui_manager.network_manager.packet_capture.openwrt.public.context import AutoFinish

from modules.ui_manager.network_manager.packet_capture.joblib import PCControlCodes, TimerThread, ReportType
from modules.ui_manager.network_manager.packet_capture.public.core import AbstractInterfaceUpdateWork
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage
from modules.ui_manager.network_manager.packet_capture.public.work_dir import WorkDirFactory


class OpenwrtInterfaceUpdateWork(AbstractInterfaceUpdateWork):

    def work(self, context: OPCContext, job, dumpfile):
        factory = WorkDirFactory()
        work_dir = factory.create(
            context.local_work_dir,
            context.remote_work_dir,
            context.ssh_warp,
            context.fs_type
        )
        work_dir.sync_dir()

        # 检测dumpfile的有效性
        self.update_interface(context, job, dumpfile)

        if job.mode == OpenwrtPmkidPacketCaptureJob.PCMode.Filter:
            is_capture_done = True
            for wifi in context.wifi_table.values():
                if wifi['use'] and not wifi['captured']:
                    is_capture_done = False
                    break
            if is_capture_done:
                context.warning('所有wifi都已经抓获了，结束抓包！')
                context.control(PCControlCodes.StopAllJob)
        if job.process and not job.process[1].buffer.channel.exit_status_ready() and job.line_processing_time:
            if time.time() - job.line_processing_time > (context.interval + 30):
                context.error('抓包软件长时间未响应，停止抓包，可能仍然有抓到的包。\n如果要继续抓包，请尝试再次运行抓包！')
                context.exec_cmd("killall hcxdumptool")


class OpenwrtPmkidPacketCaptureJob(AbstractPmkidPacketCaptureJob):
    """Pmkid包"""
    context: OPCContext

    class PCMode(enum.IntEnum):
        Global = enum.auto()
        Filter = enum.auto()

    def __init__(self, context: OPCContext, parent=None):
        super(OpenwrtPmkidPacketCaptureJob, self).__init__(context, parent)
        self.mode = self.PCMode.Global  # 抓包模式
        self.line_processing_time = 0
        self.process = None

    def init(self, job_thread):
        super(OpenwrtPmkidPacketCaptureJob, self).init(job_thread)
        self.line_processing_time = 0
        self.process = None

    def create_progress_bar(self):
        msg = {
            'type': PCMessage.CreateProgressBar,
            'data': {
                'text': "全局抓包" if self.mode == self.PCMode.Global else '过滤抓包',
                'icon': None,
                'format': '时间：%v/{}秒'.format(str(self.context.auto_finish)),
                'minimum': 0,
                'maximum': self.context.auto_finish,
                'value': 0
            }
        }
        self.context.send_message(msg, PCMessage.ProgressBar)

    def update_progress_bar(self, value):
        msg = {
            'type': PCMessage.UpdateProgressBar,
            'data': {
                'value': value
            }
        }
        self.context.send_message(msg, PCMessage.ProgressBar)

    def delete_progress_bar(self):
        msg = {
            'type': PCMessage.DeleteProgressBar,
            'data': None
        }
        self.context.send_message(msg, PCMessage.ProgressBar)

    def job(self):
        # 创建进度条
        self.create_progress_bar()

        # 创建工作目录
        context = self.context
        context.create_work_dir()

        # ssh客户端
        ssh_warp: SSHClientWarp = context.ssh_warp
        sftp = ssh_warp.open_sftp()
        dumpfile = ssh_warp.path.unique_filename(context.remote_work_dir, 'dumpfile', '.pcapng')
        self.temps.append(dumpfile)

        context.text('全局抓包开始' if self.mode == self.PCMode.Global else '过滤抓包开始')
        if self.mode == self.PCMode.Global:
            cmd = f"hcxdumptool -i {context.interface} -o '{dumpfile}' --active_beacon --enable_status=15"
        else:  # Filter

            ap_mac_file = ssh_warp.path.unique_filename(context.remote_work_dir, 'ap_mac_filter')
            ap_mac_list = []
            for wifi in context.wifi_table.values():
                if wifi['use']:
                    ap_mac_list.append(wifi['bssid'].replace(':', ''))
            ap_mac_list_text = '\n'.join(ap_mac_list)
            if ssh_warp.path.exists(ap_mac_file):
                ssh_warp.path.remove(ap_mac_file)
            sftp.put_bytes(ap_mac_list_text.encode('utf8'), ap_mac_file)

            cmd = (f"hcxdumptool -i {context.interface}"
                   f" -o '{dumpfile}' --filtermode=2 --filterlist_ap='{ap_mac_file}' --enable_status=15")
        # 启动抓包程序
        self.process = ssh_warp.exec(cmd)

        channel: paramiko.Channel = self.process[1].buffer.channel
        channel.settimeout(1.0)
        cache = []

        # 等待 hcxdumptool 启动
        while not channel.exit_status_ready():  # ssh管道没有关闭
            # 如果已经停止或者进程已经退出则停止
            if self.status != self.JobStatus.Running:
                break
            is_running = context.exec_cmd("pidof hcxdumptool", rm_lf=True)
            if is_running:
                break
        if channel.exit_status_ready():
            context.error('未能成功启动抓包软件！')

        # 运行检测线程 定时检测抓包结果
        self.line_processing_time = time.time()  # 初始化行处理时间
        timer_thread = self.start_interface_update(dumpfile)
        # 自动结束数据 超时时间
        auto_finish = AutoFinish()
        auto_finish.prev_time = time.time()
        auto_finish.finish_time = self.context.auto_finish
        auto_finish.prev_table = copy.deepcopy(self.context.wifi_table)

        while not channel.exit_status_ready():
            # 检查是否满足结束条件
            self.line_processing_time = time.time()
            if context.wifi_table != auto_finish.prev_table:  # 如果抓到新的包，重置计时器
                auto_finish.prev_time = time.time()
                auto_finish.prev_table = copy.deepcopy(self.context.wifi_table)
                # 更新进度条
                self.update_progress_bar(0)
            else:  # 结束抓包
                # 更新进度条
                value = int(time.time() - auto_finish.prev_time)
                self.update_progress_bar(value)
                if ((time.time() - auto_finish.prev_time) >= auto_finish.finish_time) and auto_finish.finish_time:
                    self.context.warning('已超出自动结束时间，结束抓包！')
                    break

            # 如果已经停止或者进程已经退出则停止
            if self.status != self.JobStatus.Running:
                break
            is_running = context.exec_cmd("pidof hcxdumptool", rm_lf=True)
            if not is_running:
                break

            # 读取程序输出
            if self._process_output(ssh_warp, channel, cache, 1.0):
                continue
        self._process_output(ssh_warp, channel, cache, 0.5)
        self._kill_hcxdumotool()
        self.stop_interface_update(timer_thread)

        # 保存抓包结果
        self.save_hccapx(dumpfile)
        context.text('全局抓包结束' if self.mode == self.PCMode.Global else '过滤抓包结束')
        # 移除进度条
        self.delete_progress_bar()

        self.context.report(ReportType.Info, '全局抓包结束' if self.mode == self.PCMode.Global else '过滤抓包结束')

    def _process_output(self, ssh_warp, channel, cache, timeout=1.0):
        try:
            read_list, _, _ = select.select([channel.fileno()], [], [], timeout)
            if read_list:
                text, data = ssh_warp._read_ssh_buffer(channel)
                text, data = ssh_warp._dispose_cache(cache, text, data, [])
                if text:
                    cache.clear()
                    self.context.text(text)
        except Exception:
            return True
        return False

    def _kill_hcxdumotool(self):
        result = self.context.exec_cmd("pidof hcxdumptool", rm_lf=True)
        if self.process and result:
            self.context.exec_cmd("killall hcxdumptool")

    def start_interface_update(self, dumpfile):
        work = OpenwrtInterfaceUpdateWork(args=(self.context, self, dumpfile))
        timer_thread = TimerThread(work, self.context.interval * 1000)
        timer_thread.start()
        return timer_thread

    def stop_interface_update(self, timer_thread):
        try:
            timer_thread.quit()
            timer_thread.wait(100)
            timer_thread.setTerminationEnabled(True)
            timer_thread.terminate()
        except Exception:
            pass

    def clean(self):
        """
        任务被停止时调用，用于清理
        :return:
        """
        self.process = None
        for file in self.temps:  # 删除我们在抓包过程中记录的所有产生的临时文件
            if not os.path.exists(file):  # 我们只处理存在的文件
                continue
            ShellExec.sudo_exec(f"rm -f {file} 2>/dev/null")


class OpenwrtGlobalPacketCaptureJob(OpenwrtPmkidPacketCaptureJob):
    """全局抓包"""
    name = 'OpenwrtGlobalPacketCaptureJob'
    context: OPCContext

    def __init__(self, context: OPCContext, parent=None):
        super(OpenwrtGlobalPacketCaptureJob, self).__init__(context, parent)
        self.mode = self.PCMode.Global  # 抓包模式


class OpenwrtFilterPacketCaptureJob(OpenwrtPmkidPacketCaptureJob):
    """ 过滤抓包"""
    name = 'OpenwrtFilterPacketCaptureJob'
    context: OPCContext

    def __init__(self, context: OPCContext, parent=None):
        super(OpenwrtFilterPacketCaptureJob, self).__init__(context, parent)
        self.mode = self.PCMode.Filter  # 抓包模式
