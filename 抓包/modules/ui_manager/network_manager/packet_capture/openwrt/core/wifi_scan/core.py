__all__ = [
    'OpenwrtWifiScanJob'
]
import time

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QSpinBox, QVBoxLayout, QPushButton

from modules.ui_manager.network_manager.packet_capture.joblib import PCErrorCodes, PCControlCodes, PCMessageBase
from modules.ui_manager.network_manager.packet_capture.public.airodump_ng import OpenWrtAirodumpNgScan
from modules.ui_manager.network_manager.packet_capture.public.core import AbstractScanWifiJob
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage


class OpenwrtWifiScanJob(AbstractScanWifiJob):
    name = 'ScanWifiJob'
    context: OPCContext
    wifi_table_updated = Signal(dict)

    def create_progress_bar(self):
        msg = {
            'type': PCMessage.CreateProgressBar,
            'data': {
                'text': "扫描信号",
                'icon': None,
                'format': '时间：%v/{}秒'.format(str(self.context.scan_time)),
                'minimum': 0,
                'maximum': self.context.scan_time,
                'value': 0
            }
        }
        self.context.send_message(msg, PCMessage.ProgressBar)

    def modify_progress_bar(self, value):
        msg = {
            'type': PCMessage.ModifyProgressBar,
            'data': {
                'format': '时间：%v/{}秒'.format(str(self.context.scan_time)),
                'maximum': self.context.scan_time,
                'value': value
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
        self.clear_interface()

        # 创建工作目录
        context = self.context
        context.create_work_dir()

        # start scan
        scan = OpenWrtAirodumpNgScan(context)
        scan.updated.connect(self.update_interface)
        scan.start()

        # 等待用户设置的时间，扫描信号
        start_time = time.time()
        scan_time = context.scan_time  # 记录上一个扫描时间，用于检测扫描时间是否被用户修改
        while scan.poll() is None:
            current_time = int(time.time() - start_time)

            # 检测扫描时间是否被用户修改
            if context.scan_time != scan_time:
                self.modify_progress_bar(current_time)
                scan_time = context.scan_time
            else:
                # 更新进度条
                self.update_progress_bar(current_time)
            if (time.time() - start_time) >= context.scan_time:
                break

            if self.status != self.JobStatus.Running:
                break
            time.sleep(1)
        scan.stop()

        wifi_table = scan.result()
        if not wifi_table and self.status == self.JobStatus.Running:
            error_codes = [PCErrorCodes.PublicScanFailed]
            context.control(PCControlCodes.StopAllJob)
            context.send_message(error_codes, PCMessageBase.ErrorCodes)

        context.success('扫描wifi信号完成')

        self.context.work_dir.destroy()
        # 移除进度条
        self.delete_progress_bar()

    def update_interface(self, wifi_table):
        """
        扫描检测到的信号信息储存文件,检索wifi信息并刷新界面显示
        :return:
        """
        msg = dict(
            type=PCMessage.CreateTreeItems,
            data=wifi_table
        )
        self.context.send_message(msg, PCMessage.UpdateInterface)
        return wifi_table

    def clear_interface(self):
        self.context.wifi_table.clear()

        msg = dict(
            type=PCMessage.CreateTreeItems,
            data=self.context.wifi_table
        )
        self.context.send_message(msg, PCMessage.UpdateInterface)

class OpenwrtWifiScanInterface(QDialog):

    def __init__(self, context: OPCContext, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置扫描时间")
        self.context = context

        self.setup_ui()
        self.slots()

    def setup_ui(self):
        vbox = QVBoxLayout()
        hbox = QHBoxLayout()
        signal_scan_time_label = QLabel("扫描时间")
        self.ok_btn = QPushButton("确认")
        self.signal_scan_time = QSpinBox()
        self.signal_scan_time.setRange(5, 120)
        self.signal_scan_time.setSuffix('秒')
        self.signal_scan_time.setToolTip('信号扫描时长，\n'
                                         '扫描信号时会扫描设置的时长，\n'
                                         '范围是:5-120')
        hbox.addWidget(signal_scan_time_label)
        hbox.addWidget(self.signal_scan_time)
        vbox.addLayout(hbox)
        vbox.addWidget(self.ok_btn)
        self.setLayout(vbox)

    def slots(self):
        self.ok_btn.clicked.connect(self.close)
        self.signal_scan_time.setValue(self.context.scan_time)
        self.signal_scan_time.valueChanged.connect(lambda v: setattr(self.context, 'scan_time', v))