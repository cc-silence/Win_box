__all__ = [
    'FilterTcpdumpPacketCaptureJob'
]

import enum
import time

from utils import Utils
from modules.ui_manager.network_manager.packet_capture.joblib import Job, ReportType
from modules.ui_manager.network_manager.packet_capture.public.airodump_ng import OpenWrtAirodumpNgDump
from modules.ui_manager.network_manager.packet_capture.public.core import AbstractJob
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.openwrt.public.context import AutoFinish
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage


class FilterTcpdumpPacketCaptureJob(AbstractJob):
    name = "FilterTcpdumpPacketCaptureJob"
    context: OPCContext

    class PCMode(enum.IntEnum):
        Global = enum.auto()
        Filter = enum.auto()

    def __init__(self, context: OPCContext, parent=None):
        super().__init__(context, parent=parent)
        self.mode = self.PCMode.Filter  # 抓包模式
        self._hccapxs = []

    def init(self, job_thread):
        super().init(job_thread)
        self._hccapxs.clear()

    def create_progress_bar(self):
        wifi_list = self.select_wifi_list(self.context.wifi_table)

        msg = {
            'type': PCMessage.CreateProgressBar,
            'data': {
                'text': "全局抓包" if self.mode == self.PCMode.Global else '过滤抓包',
                'icon': None,
                'format': '时间：%v(1)/{}({})秒'.format(str(self.context.auto_finish), len(wifi_list)),
                'minimum': 0,
                'maximum': self.context.auto_finish,
                'value': 0
            }
        }
        self.context.send_message(msg, PCMessage.ProgressBar)

    def modify_progress_bar(self, value, stage):
        wifi_list = self.select_wifi_list(self.context.wifi_table)
        msg = {
            'type': PCMessage.ModifyProgressBar,
            'data': {
                'format': '进度：%v({})/{}({})秒'.format(stage, str(self.context.auto_finish), len(wifi_list)),
                # 0(1)/180(2)
                'value': value,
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

        # 创建抓包工作目录
        self.context.create_work_dir()
        wifi_list = self.select_wifi_list(self.context.wifi_table)
        for i, bssid in enumerate(wifi_list):
            self.modify_progress_bar(0, i + 1)  # 重置进度条
            if self.capture(bssid):  # 如果返回True则表示停止
                break
        self.capture_finish()
        self.delete_progress_bar()
        self.context.report(ReportType.Info, "抓包结束！")

    def capture(self, bssid):
        """
        执行抓包命令，捕获指定AP的握手包
        :param bssid:
        :return:
        """
        context = self.context
        dump = OpenWrtAirodumpNgDump(bssid, context=self.context)
        dump.captured.connect(self.capture_handshake)
        dump.start()

        auto_finish = AutoFinish()
        auto_finish.prev_time = time.time()
        auto_finish.finish_time = context.auto_finish
        is_stop = False
        while dump.poll() is None:
            if self.is_timeout(auto_finish.prev_time) and not dump.output:
                # 超时停止抓包
                break
            if self.status != Job.JobStatus.Running:
                is_stop = True  # 使用超时来终止抓包
                break
            current_time = time.time() - auto_finish.prev_time
            self.update_progress_bar(current_time)
            time.sleep(1)  # 睡眠1秒钟，不要那么快！
        dump.stop()
        if dump.output:
            self._hccapxs.append(dump.output)
        return is_stop

    def capture_handshake(self, bssid, hccapx_file):
        """
        捕获到握手包的槽函数
        :param bssid:
        :param hccapx_file:
        :return:
        """
        self._hccapxs.append(hccapx_file)  # 加入到合并列表

        wifi_info = self.context.wifi_table[bssid]
        wifi_info['captured'] = True

        self.update_interface()

    def update_interface(self):
        """
        刷新界面显示，一般在抓到包后执行
        :return:
        """
        context = self.context
        msg = dict(
            type=PCMessage.UpdateTreeItems,
            data=context.wifi_table
        )
        context.send_message(msg, context.message.UpdateInterface)

    def select_wifi_list(self, wifi_table):
        """
        过滤出需要抓包的信号列表
        :param wifi_table:
        :return:
        """
        result = []
        for bssid, wifi_info in wifi_table.items():
            if not wifi_info['use'] or wifi_info['captured']:
                # 过滤抓包对于没有勾选或者已经捕获的包跳过
                continue
            result.append(bssid)
        return result

    def capture_finish(self):
        """
        抓包完成，打开抓包目录
        :return:
        """
        time.sleep(1)
        context = self.context
        _hccapxs = list(set(self._hccapxs))
        if _hccapxs:
            Utils.open_dir(context.save_dir)

    def is_timeout(self, start_time):
        return self.context.auto_finish and time.time() - start_time >= self.context.auto_finish
