__all__ = [
    'AbstractWebCheckJob',
    'AbstractEnvironmentCheckJob',
    'AbstractScanWifiJob',
    'AbstractInterfaceUpdateWork',
    'PCMessageBase',
]

import abc
import os

from mlib.file_tool import unique_filename
from mlib.shell_exec import ShellExec
from mlib.web_tool import WebTool
from modules.ui_manager.network_manager.packet_capture.joblib.job import Job, JobTypes
from modules.ui_manager.network_manager.packet_capture.joblib.context import PCContext, PCMessageBase
from modules.ui_manager.network_manager.packet_capture.joblib.timer import TimerWork
from modules.ui_manager.network_manager.packet_capture.public.pcap_utils import (analysis_pcap_handshake,
                                                                                 analysis_hccapx_handshake)
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage


class AbstractJob(Job):
    @abc.abstractmethod
    def job(self):
        raise NotImplementedError

    def clean(self):
        if self.context.work_dir:
            self.context.work_dir.destroy()
            self.context.work_dir = None


class AbstractEnvironmentCheckJob(AbstractJob):
    name = "EnvironmentCheckJob"


class AbstractScanWifiJob(AbstractJob):
    name = 'ScanWifiJob'

    def __init__(self, context: PCContext, parent=None):
        super(AbstractScanWifiJob, self).__init__(context, job_type=JobTypes.LJob, parent=parent)


class AbstractInterfaceUpdateWork(TimerWork):
    @abc.abstractmethod
    def work(self, context: PCContext, job, dumpfile):
        raise NotImplementedError

    def update_interface(self, context: PCContext, job, dumpfile):
        self.update_interface_hccapx(context, job, dumpfile)

    def update_interface_pcap(self, context: PCContext, job, dumpfile):
        if os.path.exists(dumpfile):
            pcap_file = unique_filename(context.work_dir.local_dir, 'test', '.pcap')
            job.temps.append(pcap_file)

            ShellExec.sudo_exec(f"tshark -F pcap -r '{dumpfile}' -w '{pcap_file}' >/dev/null 2>/dev/null")
            if os.path.exists(pcap_file):

                # 读取封包信息
                if analysis_pcap_handshake(context.wifi_table, pcap_file):
                    ShellExec.sudo_exec(f"rm -f {pcap_file} >/dev/null 2>/dev/null")
                    msg = dict(
                        type=PCMessage.UpdateTreeItems,
                        data=context.wifi_table
                    )
                    context.send_message(msg, context.message.UpdateInterface)

    def update_interface_hccapx(self, context: PCContext, job, dumpfile):
        if os.path.exists(dumpfile):
            hccapx_file = unique_filename(context.work_dir.local_dir, 'test', '.hccapx')
            job.temps.append(hccapx_file)
            ShellExec.sudo_exec(f"hcxpcapngtool --hccapx='{hccapx_file}' '{dumpfile}'  >/dev/null 2>/dev/null")

            # 读取封包信息
            if analysis_hccapx_handshake(context.wifi_table, hccapx_file):
                ShellExec.sudo_exec(f"rm -f {hccapx_file} >/dev/null 2>/dev/null")
                msg = dict(
                    type=PCMessage.UpdateTreeItems,
                    data=context.wifi_table
                )
                context.send_message(msg, context.message.UpdateInterface)


class AbstractWebCheckJob(AbstractJob):
    name = 'WebCheckJob'

    @classmethod
    def web_testing_by_foreign(cls):
        """
        测试外网连接状态
        :return:
        """
        try:
            html = WebTool.connect("https://www.google.com", use_proxy=True, timeout=30)
            return True
        except Exception as e:
            pass
        return False

class AbstractCrackPackWork(TimerWork):
    pass