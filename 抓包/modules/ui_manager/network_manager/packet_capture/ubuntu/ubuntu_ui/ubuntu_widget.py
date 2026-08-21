import enum
import os
import re
import getpass

import PySide6.QtGui
from PySide6.QtGui import QStandardItem, QStandardItemModel
import PySide6.QtWidgets
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon, QFontMetrics, QMovie
from PySide6.QtWidgets import (QWidget, QSplitter,
                               QPushButton, QGridLayout,
                               QHBoxLayout, QMessageBox,
                               QVBoxLayout, QFrame,
                               QTreeWidget,
                               QTreeWidgetItem, QSpacerItem,
                               QSizePolicy, QProgressBar, QDialog, QTableView,
                               )
from PySide6.QtCore import (Signal)
from message import Message
from mlib import get_app
from mlib.app_refresh import AppRefresh
from mlib.shell_exec import ShellExec
from mlib.web_tool import WebTool
from mlib.widgets import Console  # , DirSelectWidget
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage
from utils import Utils
from modules.ui_manager.network_manager.packet_capture.ubuntu.core.core_ubuntu import *
from modules.ui_manager.network_manager.packet_capture.ubuntu.core.core_ubuntu import CrackPackJob
from modules.ui_manager.network_manager.packet_capture.joblib import (ErrorTranslate,
                                                                      ReportType,
                                                                      JobPool,
                                                                      PCControlCodes,
                                                                      PCContext)

from QtUI.opwrt_packet_capture.ubuntu_pmkid_settings_ui import Ui_UbuntuPmkidSettings
from QtUI.opwrt_packet_capture.ubuntu_crack_packet_ui import Ui_UbuntuCrackPacket
from QtUI.network_packet_capture import (UbuntuPmkidInterface_ui, UbuntuPacketCaptureInterface_ui)



class UbuntuPmkidDownloadPool(JobPool):
    def __init__(self, context, parent=None):
        super(UbuntuPmkidDownloadPool, self).__init__(context, 1, parent)
        self.job1 = UbuntuWebCheckJob(context)
        self.job2 = UbuntuPmkidDownloadJob(context)
        self.jobs.append(self.job1)
        self.jobs.append(self.job2)

        self.job2.finished.connect(lambda: WebTool.remove_apt_conf())


class UbuntuPmkidInstallPoll(JobPool):
    def __init__(self, context, parent=None):
        super(UbuntuPmkidInstallPoll, self).__init__(context, 1, parent)
        self.job1 = UbuntuPmkidInstallJob(context)
        self.jobs.append(self.job1)


class CrackPackPool(JobPool):
    def __init__(self, context, parent=None):
        super().__init__(context, 1, parent)
        self.job1 = CrackPackJob(context)
        self.jobs.append(self.job1)


# 全局抓包
class UbuntuGPC(JobPool):
    def __init__(self, context, parent=None):
        super(UbuntuGPC, self).__init__(context, 1, parent)

        self.job1 = EnvironmentCheckJob(context)
        self.job2 = ScanWifiJob(context)
        self.job3 = UbuntuGlobalPacketCaptureJob(context)
        self.jobs.append(self.job1)
        self.jobs.append(self.job2)
        self.jobs.append(self.job3)


# 信号扫描
class UbuntuSPC(JobPool):
    def __init__(self, context, parent=None):
        super(UbuntuSPC, self).__init__(context, 1, parent)

        self.job1 = EnvironmentCheckJob(context)
        self.job2 = ScanWifiJob(context)
        self.jobs.append(self.job1)
        self.jobs.append(self.job2)


# 过滤抓包
class UbuntuFPC(JobPool):
    def __init__(self, context, parent=None):
        super(UbuntuFPC, self).__init__(context, 1, parent)

        self.job1 = EnvironmentCheckJob(context)
        self.job2 = UbuntuFilterPacketCaptureJob(context)
        self.jobs.append(self.job1)
        self.jobs.append(self.job2)


class UbuntuWifiTree(QTreeWidget):
    class TreeType(enum.IntEnum):
        Global = enum.auto()
        Filter = enum.auto()

    def __init__(self, tree_type=TreeType.Global, parent=None):
        super(UbuntuWifiTree, self).__init__(parent)
        self.tree_type = tree_type
        self._sort_index = None
        self._order = None
        self.unkown_icon = QIcon(":/icons/images/icons/unkown_small.png")
        self.ok_icon = QIcon(":/icons/images/icons/ok_small.png")

        self.setup_ui()
        self.slots()

    def slots(self):
        self.setSortingEnabled(True)
        # self.header().setSectionsClickable(True)
        # self.header().sectionClicked.connect(self.on_sort_items)

    def setup_ui(self):
        self.header_labels = ['路由器Mac', '信号强度', '信标', '数据', '信道', 'wifi名称', '客户端']
        self.index_map = dict(
            bssid=0,
            power=1,
            beacon=2,
            iv=3,
            channel=4,
            essid=5,
            client=6
        )

        self.setColumnCount(7)
        self.setHeaderLabels(self.header_labels)
        self.setRootIsDecorated(False)

    def add_item(self, wifi):
        item = QTreeWidgetItem(self)

        client_count = len(wifi['client']) if 'client' in wifi else 0

        item.setText(self.index_map['bssid'], wifi['bssid'])
        item.setText(self.index_map['power'], wifi['power'])
        item.setText(self.index_map['beacon'], wifi['beacon'])
        item.setText(self.index_map['iv'], wifi['iv'])
        item.setText(self.index_map['channel'], wifi['channel'])
        item.setText(self.index_map['essid'], wifi['essid'])
        item.setText(self.index_map['client'], str(client_count))
        if self.tree_type == self.TreeType.Filter:
            item.setCheckState(0, Qt.Unchecked)
        return item

    def update_item(self, wifi):
        item = None
        for i in range(self.topLevelItemCount()):
            top_item = self.topLevelItem(i)
            if top_item.text(0) == wifi['bssid']:
                item = top_item
                break
        if not item:
            item = self.add_item(wifi)

        if wifi['captured']:
            item.setIcon(0, self.ok_icon)
        else:
            item.setIcon(0, self.unkown_icon)

    def items_by_table(self, wifi_table):
        for id, data in wifi_table.items():
            self.update_item(data)

    def resizeEvent(self, event: PySide6.QtGui.QResizeEvent):
        # 更新表头的列宽
        width = self.width()
        sections = [0.25, 0.1, 0.1, 0.1, 0.05, 0.15, 0.25]
        font_metrics = QFontMetrics(self.font())

        for column, section in enumerate(sections):
            column_widths = []
            for row in range(self.topLevelItemCount()):
                item = self.topLevelItem(row)
                text = item.text(column)
                pad = 0
                if column == 0:
                    pad = 72

                header_width = font_metrics.size(Qt.TextExpandTabs, self.header_labels[column], 0).width() + 10
                text_width = font_metrics.size(Qt.TextExpandTabs, text, 0).width() + pad
                column_widths.append(header_width if text_width < header_width else text_width)
            if column_widths:
                column_width = max(column_widths)
            else:
                column_width = int(width * section)
            self.header().resizeSection(column, column_width)
        super(UbuntuWifiTree, self).resizeEvent(event)

    def on_sort_items(self, index):
        order = Qt.SortOrder.AscendingOrder
        if self._sort_index == index:
            if order == self._order:
                order = Qt.SortOrder.DescendingOrder
        self.sortItems(index, order)
        self._sort_index = index
        self._order = order


class UbuntuGlobalWifiTree(UbuntuWifiTree):
    def __init__(self, parent=None):
        super(UbuntuGlobalWifiTree, self).__init__(UbuntuWifiTree.TreeType.Global, parent)


class UbuntuFilterWifiTree(UbuntuWifiTree):
    def __init__(self, parent=None):
        super(UbuntuFilterWifiTree, self).__init__(UbuntuWifiTree.TreeType.Filter, parent)




class UbuntuPmkidSettings(QWidget, AppRefresh, Ui_UbuntuPmkidSettings):
    """抓包设置界面"""
    def __init__(self, context: PCContext, parent=None):
        super(UbuntuPmkidSettings, self).__init__(parent)
        self.setupUi(self)

        self.context = context

        self.download_pool = UbuntuPmkidDownloadPool(self.context)
        self.install_pool = UbuntuPmkidInstallPoll(self.context)

        self.loading_gif = ":/icons/images/icons/loading.gif"
        self.loading_movie = QMovie(self.loading_gif)
        self.movie_btns = []

        self.setup_ui()
        self.slots()
        self.init()

    def on_post_message(self, msg, msg_type: PCMessage):
        if msg_type == PCMessage.Control:
            if msg == PCControlCodes.StopAllJob:
                self.context.stop()
                self.context.wait()
        elif msg_type == PCMessage.Report:
            report_type = msg['type']
            report = msg['msg']
            if report_type == ReportType.Info:
                Message.info(report, self)
            elif report_type == ReportType.Warning:
                Message.warning(report, self)
            elif report_type == ReportType.Error:
                Message.error(report, self)
        elif msg_type == PCMessage.ErrorCodes:
            error_codes = msg
            for error_code in error_codes:
                error_text = ErrorTranslate.translate(error_code)

                Message.error(f'error: {error_code}\n{error_text}', self)
        elif msg_type == PCMessage.UpdateInterface:
            pass
        elif msg_type == PCMessage.Text:
            # Text
            self.console.append(msg)
        elif msg_type == PCMessage.Info:
            msg = f'<font style="color: #ffffff;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Warning:
            msg = f'<font style="color: #ffb900;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Error:
            msg = f'<font style="color: #c92a2a;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Running:
            pass
        elif msg_type == PCMessage.Stop:
            pass
        elif msg_type == PCMessage.JobStart:
            pass
        elif msg_type == PCMessage.JobStop:
            pass
        elif msg_type == PCMessage.PoolStart:
            pool = msg
            if pool == self.download_pool:
                self.movie_btns.append(self.start_download_btn)
                self.loading_movie.start()
            elif pool == self.install_pool:
                self.movie_btns.append(self.start_install_btn)
                self.loading_movie.start()
            self.console.clear()
            self.console.move_to_end()
        elif msg_type == PCMessage.PoolStop:
            pool = msg
            if pool == self.download_pool:
                self.start_download_btn.setIcon(QIcon())
                self.loading_movie.stop()
                if self.start_download_btn in self.movie_btns:
                    self.movie_btns.remove(self.start_download_btn)
            elif pool == self.install_pool:
                self.start_install_btn.setIcon(QIcon())
                self.loading_movie.stop()
                if self.start_install_btn in self.movie_btns:
                    self.movie_btns.remove(self.start_install_btn)
        # print(msg_type, ':', msg)

    def setup_ui(self):
        self.splitter = QSplitter(self)
        self.splitter.setOrientation(Qt.Horizontal)

        self.install_package_path.setLabelText("安装包储存路径：")

        self.scan_interface.setIcon(QIcon(':/icons/images/icons/update_menu.png'))
        self.scan_interface.setFixedSize(QSize(26, 26))
        # 抓包保存路径
        self.save_path.setLabelText('抓包储存路径：')

        space_item = QSpacerItem(20, 40, QSizePolicy.Minimum, QSizePolicy.Expanding)
        self.layout_setting.addSpacerItem(space_item)

        self.splitter.addWidget(self.container)
        self.console = Console(self.splitter)
        self.splitter.addWidget(self.console)
        self.grid_layout.addWidget(self.splitter)

    def init(self):
        app = get_app()
        cfg = self.context.config
        gsc = app.config_manager.get_config('global')

        # 初始化网卡
        _, network_info, _ = ShellExec.exec('iwconfig 2>/dev/null')
        wlans = re.findall(r'wlan\d+ ', network_info)
        self.interface.addItems(wlans)
        if self.context.interface in wlans:
            self.interface.setCurrentText(self.context.interface)

        # 初始化抓包保存目录
        self.save_path.set_text(self.context.save_dir)

        # 初始化扫描时间
        self.signal_scan_time.setValue(self.context.scan_time)

        # 初始化界面刷新间隔
        self.interface_update_interval.setValue(self.context.interval)

        # 初始化自动结束时间
        self.auto_finish_time.setValue(self.context.auto_finish)

        # 初始化自动打开目录
        self.auto_open_dir.setChecked(cfg.get_prop('pmkid.mint.auto_open_dir'))

        # Pmkid安装
        # 版本
        self.update_version()

        # 安装包路径
        self.install_package_path.set_text(self.context.install_package_dir)

        # 代理IP和端口
        self.proxy_ip.setText(gsc.get_prop('proxy.ip'))
        self.proxy_port.setValue(gsc.get_prop('proxy.port'))

    def slots(self):
        app = get_app()
        gsc = app.config_manager.get_config('global')
        cfg = self.context.config
        self.proxy_ip.editingFinished.connect(lambda: gsc.set_prop('proxy.ip', self.proxy_ip.text()))
        self.proxy_port.editingFinished.connect(lambda: gsc.set_prop('proxy.port', self.proxy_port.value()))

        self.install_package_path.textChanged.connect(self.install_package_dir_changed)
        self.scan_interface.clicked.connect(self.on_scan_interface_clicked)
        self.start_download_btn.clicked.connect(self.on_start_download)
        self.stop_download_btn.clicked.connect(self.on_stop_download)
        self.start_install_btn.clicked.connect(self.on_start_install)
        self.stop_install_btn.clicked.connect(self.on_stop_install)
        gsc.value_changed.connect(self._on_global_config_changed)

        self.interface.currentIndexChanged.connect(
            lambda: cfg.set_prop(
                "pmkid.mint.interface",
                self.interface.currentText()
            )
        )
        self.install_pool.finished.connect(self.update_version)

        self.auto_open_dir.stateChanged.connect(lambda state:
                                                self.context.config.set_prop(
                                                    'pmkid.mint.auto_open_dir',
                                                    bool(state == Qt.Checked))
                                                )

        self.loading_movie.frameChanged.connect(self.on_movie_frame_changed)

    def update_version(self):
        _, version_text, _ = ShellExec.exec("hcxdumptool -v 2>/dev/null |awk '{print $2}'")
        version_text = version_text.rstrip('\n')
        self.pmkid_version.setText(version_text if version_text else '尚未安装')

    def install_package_dir_changed(self, package_dir):
        self.context.install_package_dir = package_dir

    def on_scan_interface_clicked(self):
        wlan = self.interface.currentText()
        with os.popen('iwconfig 2>/dev/null') as proc:
            network_info = proc.read()
        wlans = re.findall(r'wlan\d+ ', network_info)
        if not wlans:
            wlans = re.findall(r'wl.+? ', network_info)

        self.interface.clear()
        # self.interface.addItems(wlans)
        self.interface.addItems(wlans)
        if wlan in wlans:
            self.interface.setCurrentText(wlan)
            self.context.text('网卡已接入')
        else:
            self.context.warning('未检测到网卡插入')
        self.context.interface = self.interface.currentText()

    def on_start_download(self):
        if self.context.status == self.context.PCStatus.Stop:
            self.download_pool.start()

    def on_stop_download(self):
        self.download_pool.stop()
        self.download_pool.wait()

    def on_start_install(self):
        if self.context.status == self.context.PCStatus.Stop:
            self.install_pool.start()

    def on_stop_install(self):
        self.install_pool.stop()
        self.install_pool.wait()

    def on_movie_frame_changed(self):
        for btn in self.movie_btns:
            btn.setIcon(self.loading_movie.currentPixmap())
        self.refresh()

    def _on_global_config_changed(self, attr, value):
        if attr == 'proxy.ip':
            self.proxy_ip.blockSignals(True)
            self.proxy_ip.setText(value)
            self.proxy_ip.blockSignals(False)
        elif attr == 'proxy.port':
            self.proxy_port.blockSignals(True)
            self.proxy_port.setValue(value)
            self.proxy_port.blockSignals(False)


class UbuntuPacketCaptureInterface(QWidget, AppRefresh, UbuntuPacketCaptureInterface_ui.Ui_Form):
    def __init__(self, context: PCContext, parent=None):
        super(UbuntuPacketCaptureInterface, self).__init__(parent)
        self.context = context
        self.loading_gif = ":/icons/images/icons/loading.gif"
        self.loading_movie = QMovie(self.loading_gif)
        self.movie_btns = []

    def on_post_message(self, msg, msg_type: PCMessage):
        if msg_type == PCMessage.Control:
            if msg == PCControlCodes.StopAllJob:
                self.context.stop()
                self.context.wait()
        elif msg_type == PCMessage.Report:
            report_type = msg['type']
            report = msg['msg']
            if report_type == ReportType.Info:
                Message.info(report, self)
            elif report_type == ReportType.Warning:
                Message.warning(report, self)
            elif report_type == ReportType.Error:
                Message.error(report, self)
        elif msg_type == PCMessage.ErrorCodes:
            error_codes = msg
            for error_code in error_codes:
                error_text = ErrorTranslate.translate(error_code)
                Message.error(f'error: {error_code}\n{error_text}', self)
        elif msg_type == PCMessage.UpdateInterface:
            mtype = msg['type']
            data = msg['data']
            if mtype == PCMessage.CreateTreeItems:
                self.wifi_tree.clear()
                self.wifi_tree.items_by_table(data)
            elif mtype == PCMessage.UpdateTreeItems:
                self.wifi_tree.items_by_table(data)
            elif mtype == PCMessage.ProgressTimeout:
                self.progress_timeout.setValue(data)
        elif msg_type == PCMessage.Text:
            # Text
            self.console.append(msg)
        elif msg_type == PCMessage.Info:
            msg = f'<font style="color: #ffffff;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Warning:
            msg = f'<font style="color: #ffb900;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Error:
            msg = f'<font style="color: #c92a2a;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Running:
            pass
        elif msg_type == PCMessage.Stop:
            pass

        # print(msg_type, ':', msg)

    def setup_ui(self):
        super().setupUi(self)
        # self.grid_layout = QGridLayout(self)
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        self.splitter = QSplitter(self)
        self.splitter.setOrientation(Qt.Vertical)

        # Container
        self.container = self.create_container(self.splitter)
        self.splitter.addWidget(self.container)

        # Console
        self.console = Console(self.splitter)
        self.splitter.addWidget(self.console)
        self.grid_layout.addWidget(self.splitter)

    def create_container(self, splitter):
        raise NotImplementedError


class UbuntuGlobalPacketCaptureInterface(UbuntuPacketCaptureInterface):
    """全局抓包抓包界面"""
    def __init__(self, context: PCContext, parent=None):
        super(UbuntuGlobalPacketCaptureInterface, self).__init__(context, parent)
        self.job_pool = UbuntuGPC(self.context)

        self.setup_ui()
        self.slots()

    def on_post_message(self, msg, msg_type: PCMessage):
        if msg_type == PCMessage.JobStart:
            pass
        elif msg_type == PCMessage.JobStop:
            pass
        elif msg_type == PCMessage.PoolStart:
            pool = msg
            if pool == self.job_pool:
                self.progress_timeout.setRange(0, self.context.auto_finish)
                self.progress_timeout.setValue(0)
                self.movie_btns.append(self.start_packet_capture_btn)
                self.loading_movie.start()
            self.console.clear()
            self.console.move_to_end()
        elif msg_type == PCMessage.PoolStop:
            pool = msg
            if pool == self.job_pool:
                self.start_packet_capture_btn.setIcon(QIcon())
                self.loading_movie.stop()
                if self.start_packet_capture_btn in self.movie_btns:
                    self.movie_btns.remove(self.start_packet_capture_btn)
        else:
            super(UbuntuGlobalPacketCaptureInterface, self).on_post_message(msg, msg_type)

    def create_container(self, splitter):
        container = QFrame(splitter)
        self.vbox = QVBoxLayout(container)
        self.wifi_tree = UbuntuGlobalWifiTree(container)
        self.progress_timeout = QProgressBar(self)
        self.progress_timeout.setValue(0)
        self.progress_timeout.setFormat('超时时间: %v 秒')
        self.vbox.addWidget(self.wifi_tree)
        self.vbox.addWidget(self.progress_timeout)
        return container

    def setup_ui(self):
        super(UbuntuGlobalPacketCaptureInterface, self).setup_ui()
        # UbuntuGlobalPacketCaptureInterface_ui.Ui_Form.setupUi(self, self)
        # UbuntuGlobalPacketCaptureInterface_ui.Ui_Form.retranslateUi(self, self)
        hbox = QHBoxLayout()
        self.start_packet_capture_btn = QPushButton("开始抓包", self)
        self.stop_packet_capture_btn = QPushButton("停止抓包", self)
        self.clear_btn = QPushButton("清除信息", self)
        hbox.addWidget(self.start_packet_capture_btn)
        hbox.addWidget(self.stop_packet_capture_btn)
        hbox.addWidget(self.clear_btn)
        self.grid_layout.addLayout(hbox, 1, 0, 1, 1)

    def slots(self):
        self.start_packet_capture_btn.clicked.connect(self.on_start_packet_capture)
        self.stop_packet_capture_btn.clicked.connect(self.on_stop_packet_capture)

        # 绑定槽函数
        self.clear_btn.clicked.connect(self.console.clear)

        self.loading_movie.frameChanged.connect(self.on_movie_frame_changed)

    def on_start_packet_capture(self):
        if self.job_pool.status == self.job_pool.JPStatus.Stop:
            self.job_pool.start()
        else:
            self.context.report(ReportType.Warning, '当前任务已经运行，请先停止任务后再试！')

    def on_stop_packet_capture(self):
        if self.job_pool.status != self.job_pool.JPStatus.Stop:
            self.job_pool.stop()
            self.job_pool.wait()
        else:
            self.context.report(ReportType.Info, '没有需要停止的任务')

    def on_movie_frame_changed(self):
        for btn in self.movie_btns:
            btn.setIcon(self.loading_movie.currentPixmap())
        self.refresh()


class UbuntuFilterPacketCaptureInterface(UbuntuPacketCaptureInterface):
    """过滤抓包抓包界面"""
    def __init__(self, context: PCContext, parent=None):
        super(UbuntuFilterPacketCaptureInterface, self).__init__(context, parent)

        self.scan_job = UbuntuSPC(context)
        self.pc_job = UbuntuFPC(context)

        self.setup_ui()
        self.slots()

    def on_post_message(self, msg, msg_type: PCMessage):
        if msg_type == PCMessage.JobStart:
            pass
        elif msg_type == PCMessage.JobStop:
            pass
        elif msg_type == PCMessage.PoolStart:
            pool = msg
            if pool == self.scan_job:
                self.movie_btns.append(self.start_scan_btn)
                self.loading_movie.start()
            elif pool == self.pc_job:
                self.progress_timeout.setRange(0, self.context.auto_finish)
                self.progress_timeout.setValue(0)
                self.movie_btns.append(self.start_packet_capture_btn)
                self.loading_movie.start()
            self.console.clear()
            self.console.move_to_end()
        elif msg_type == PCMessage.PoolStop:
            pool = msg
            if pool == self.scan_job:
                self.start_scan_btn.setIcon(QIcon())
                self.loading_movie.stop()
                if self.start_scan_btn in self.movie_btns:
                    self.movie_btns.remove(self.start_scan_btn)
            elif pool == self.pc_job:
                self.start_packet_capture_btn.setIcon(QIcon())
                self.loading_movie.stop()
                if self.start_packet_capture_btn in self.movie_btns:
                    self.movie_btns.remove(self.start_packet_capture_btn)
        else:
            super(UbuntuFilterPacketCaptureInterface, self).on_post_message(msg, msg_type)

    def create_container(self, splitter):
        container = QFrame(splitter)
        self.vbox = QVBoxLayout(container)
        self.wifi_tree = UbuntuFilterWifiTree(container)
        self.progress_timeout = QProgressBar(self)
        self.progress_timeout.setValue(0)
        self.progress_timeout.setFormat('超时时间: %v 秒')
        self.vbox.addWidget(self.wifi_tree)
        self.vbox.addWidget(self.progress_timeout)

        return container

    def setup_ui(self):
        super(UbuntuFilterPacketCaptureInterface, self).setup_ui()

        hbox = QHBoxLayout()
        self.start_scan_btn = QPushButton("开始扫描", self)
        self.stop_scan_btn = QPushButton("停止扫描", self)

        self.start_packet_capture_btn = QPushButton("开始抓包", self)
        self.stop_packet_capture_btn = QPushButton("停止抓包", self)

        self.clear_btn = QPushButton("清除信息", self)
        hbox.addWidget(self.start_scan_btn)
        hbox.addWidget(self.stop_scan_btn)
        hbox.addWidget(self.start_packet_capture_btn)
        hbox.addWidget(self.stop_packet_capture_btn)
        hbox.addWidget(self.clear_btn)
        self.grid_layout.addLayout(hbox, 1, 0, 1, 1)

    def slots(self):
        self.start_scan_btn.clicked.connect(self.on_start_scan_clicked)
        self.stop_scan_btn.clicked.connect(self.on_stop_scan_clicked)
        self.start_packet_capture_btn.clicked.connect(self.on_start_packet_capture_clicked)
        self.stop_packet_capture_btn.clicked.connect(self.on_stop_packet_capture_clicked)

        # 绑定槽函数
        self.clear_btn.clicked.connect(self.console.clear)

        self.loading_movie.frameChanged.connect(self.on_movie_frame_changed)

    def on_start_scan_clicked(self):
        if self.context.jobs:
            return
        self.scan_job.start()

    def on_stop_scan_clicked(self):
        self.scan_job.stop()
        self.scan_job.wait()

    def on_start_packet_capture_clicked(self):
        if self.context.jobs:
            return
        count = self.wifi_tree.topLevelItemCount()
        use_count = 0
        captured_count = 0
        for i in range(self.wifi_tree.topLevelItemCount()):
            item = self.wifi_tree.topLevelItem(i)
            item: QTreeWidgetItem
            if item.checkState(0) == Qt.Checked:
                wifi = self.context.wifi_table.get(item.text(0))
                if wifi:
                    wifi['use'] = True
                    use_count += 1

                if wifi and wifi['captured']:
                    captured_count += 1

            else:
                wifi = self.context.wifi_table.get(item.text(0))
                if wifi:
                    wifi['use'] = False

        # 没有扫描信号或没有勾选wifi
        if count == 0 or use_count == 0:
            if count == 0:
                msg = '检测到还没有扫描wifi，请先开始扫描'
            else:
                msg = 'wifi列表中没有wifi信号，或没有勾选想要抓取的wifi'
            Message.error(msg, self)
            return

        # 选择要抓取的信号中存在已经抓取过的信号！
        if captured_count:
            msg = '选择的wifi中存在已经抓获的wifi，你确定要重新抓包吗？'
            btn = QMessageBox.warning(self, '警告', Message.format(msg), QMessageBox.Ok, QMessageBox.Cancel)
            if btn != QMessageBox.Ok:
                return

        for wifi in self.context.wifi_table.values():
            if wifi['use']:
                wifi['captured'] = False
        msg = dict(
            type=PCMessage.UpdateTreeItems,
            data=self.context.wifi_table
        )
        self.context.send_message(msg, PCMessage.UpdateInterface)

        self.pc_job.start()

    def on_stop_packet_capture_clicked(self):
        self.pc_job.stop()
        self.pc_job.wait()

    def on_movie_frame_changed(self):
        for btn in self.movie_btns:
            btn.setIcon(self.loading_movie.currentPixmap())
        self.refresh()


class UbuntuPmkidInterface(QWidget, UbuntuPmkidInterface_ui.Ui_Form):
    """整体界面"""
    def __init__(self, *args, **kwargs):
        super(UbuntuPmkidInterface, self).__init__(*args, **kwargs)
        # 配置文件
        self.nm_cfg = get_app().config_manager.get_config('network_manager')

        self.context = UPCContext(self.nm_cfg)
        self.context.message = PCMessage()
        self.tabs = {
            '全局抓包': UbuntuGlobalPacketCaptureInterface(self.context, self),
            '过滤抓包': UbuntuFilterPacketCaptureInterface(self.context, self),
            '抓包设置': UbuntuPmkidSettings(self.context, self),
            '跑包': UbuntuCrackPacket(self.context, self),
        }

        self.setup_ui()
        self.slots()

    def setup_ui(self):
        super().setupUi(self)
        # self.vbox = QVBoxLayout(self)
        # self.pmkid_tab = QTabWidget(self)
        for key, widget in self.tabs.items():
            self.pmkid_tab.addTab(widget, key)

        # self.vbox.addWidget(self.pmkid_tab)

    def slots(self):
        settings = self.tabs['抓包设置']
        settings.interface.currentTextChanged.connect(self.on_interface_changed)
        settings.save_path.textChanged.connect(self.on_save_path_changed)
        settings.signal_scan_time.valueChanged.connect(self.on_signal_scan_time_changed)
        settings.interface_update_interval.valueChanged.connect(self.on_interface_update_interval_changed)
        settings.auto_finish_time.valueChanged.connect(self.on_auto_finish_time_changed)
        self.pmkid_tab.currentChanged.connect(self.on_tab_current_changed)
        self.pmkid_tab.setCurrentIndex(self.context.page_index)

        # 连接消息处理
        self.connect_message()

    def on_interface_changed(self, interface: str):
        self.context.interface = interface

    def on_save_path_changed(self, save_path: str):
        self.context.save_dir = save_path

    def on_signal_scan_time_changed(self, t: int):
        self.context.scan_time = t

    def on_interface_update_interval_changed(self, interval: int):
        self.context.interval = interval

    def on_auto_finish_time_changed(self, auto_finish: int):
        self.context.auto_finish = auto_finish

    def on_tab_current_changed(self, index):
        """
        当前tab变更时检测当前上下问是否存在任务运行
        警告用户停止任务或者不切换tab页
        切换并重新连接当前tab页和context间的on_post_message消息处理函数
        :param index:
        :return:
        """
        if index == self.context.page_index:
            return

        changed = False
        stop_job = False

        # 检测当前是否存在运行的作业
        if self.context.status != self.context.PCStatus.Stop or self.context.jobs:
            msg = '当前视图存在运行的任务，你确定要停止任务切换到其他视图吗？'
            btn = QMessageBox.warning(self, '警告', msg, QMessageBox.Ok, QMessageBox.Cancel)
            if btn == QMessageBox.Ok:
                changed = True
                stop_job = True
            else:
                changed = False
        else:
            changed = True

        if changed:  # 更新上下文页面索引并重新连接消息处理函数
            if stop_job:
                self.context.stop()
                self.context.wait()
            self.context.page_index = index
            self.connect_message()
        else:
            self.pmkid_tab.setCurrentIndex(self.context.page_index)

    def connect_message(self):
        # TODO：暂时不能使用同一个Message处理连接所有的页面
        #  为了保证stop作业后的消息能够正确传递给切换之前的页面
        #  这里不能断开信号，并且需要创建新的消息对象用于新的页面
        #  将旧的Message储存到context的_prev_message属性，
        # try:
        #     self.context.message.post_message.disconnect(None)
        # except Exception:
        #     pass

        self.context.message = PCMessage()
        self.context.message.post_message.connect(self.pmkid_tab.currentWidget().on_post_message)

    def get_show_info(self):
        widget = self.pmkid_tab.currentWidget()
        return widget.console.get_text()




class UbuntuCrackPacket(QWidget, AppRefresh, Ui_UbuntuCrackPacket):
    """跑包界面"""
    change_crack_progress = Signal(int)

    def __init__(self, context: PCContext, parent=None):
        super().__init__(parent)
        self.setupUi(self)
        self.context = context

        self.crack_pool = CrackPackPool(self.context)

        self.loading_gif = ":/icons/images/icons/loading.gif"
        self.loading_movie = QMovie(self.loading_gif)
        self.movie_btns = []

        self.setup_ui()
        self.slots()

    def on_post_message(self, msg, msg_type: PCMessage):
        if msg_type == PCMessage.Control:
            if msg == PCControlCodes.StopAllJob:
                self.context.stop()
                self.context.wait()
        elif msg_type == PCMessage.Report:
            report_type = msg['type']
            report = msg['msg']
            if report_type == ReportType.Info:
                Message.info(report, self)
            elif report_type == ReportType.Warning:
                Message.warning(report, self)
            elif report_type == ReportType.Error:
                Message.error(report, self)
        elif msg_type == PCMessage.ErrorCodes:
            error_codes = msg
            for error_code in error_codes:
                error_text = ErrorTranslate.translate(error_code)

                Message.error(f'error: {error_code}\n{error_text}', self)
        elif msg_type == PCMessage.UpdateInterface:
            pass
        elif msg_type == PCMessage.Text:
            # Text
            self.console.append(msg)
        elif msg_type == PCMessage.Info:
            msg = f'<font style="color: #ffffff;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Warning:
            msg = f'<font style="color: #ffb900;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Error:
            msg = f'<font style="color: #c92a2a;">{msg}</font>'
            self.console.append(msg)
        elif msg_type == PCMessage.Running:
            pass
        elif msg_type == PCMessage.Stop:
            pass
        elif msg_type == PCMessage.JobStart:
            pass
        elif msg_type == PCMessage.JobStop:
            pass
        elif msg_type == PCMessage.PoolStart:
            pool = msg
            if pool == self.crack_pool:
                self.movie_btns.append(self.start_crack_btn)
                self.loading_movie.start()
            self.console.clear()
            self.console.move_to_end()
        elif msg_type == PCMessage.PoolStop:
            pool = msg
            if pool == self.crack_pool:
                self.start_crack_btn.setIcon(QIcon())
                self.loading_movie.stop()
                if self.start_crack_btn in self.movie_btns:
                    self.movie_btns.remove(self.start_crack_btn)

    def setup_ui(self):
        self.splitter = QSplitter(self)
        self.splitter.setOrientation(Qt.Horizontal)

        self.package_path.setLabelText("握手包储存路径：")
        self.context.change_crack_progress_signal = self.change_crack_progress

        self.splitter.addWidget(self.container)
        self.splitter.addWidget(self.console)
        self.grid_layout.addWidget(self.splitter)

    def slots(self):
        app = get_app()
        gsc = app.config_manager.get_config('global')
        cfg = self.context.config
        self.context.interval = 1

        self.package_path.textChanged.connect(self.package_dir_changed)
        self.start_crack_btn.clicked.connect(self.on_start_crack)
        self.stop_crack_btn.clicked.connect(self.on_stop_crack)
        self.show_password_btn.clicked.connect(self.on_show_password)

        self.loading_movie.frameChanged.connect(self.on_movie_frame_changed)
        self.change_crack_progress.connect(self.on_change_crack_progress)

    def on_change_crack_progress(self, value):
        self.crack_progress.setValue(value)

    def package_dir_changed(self, package_dir):
        self.context.package_dir = package_dir

    def on_start_crack(self):
        if self.context.status == self.context.PCStatus.Stop:
            self.crack_pool.start()

    def on_stop_crack(self):
        self.crack_pool.stop()
        self.crack_pool.wait()

    def on_show_password(self):
        messagebox = QDialog(self)
        messagebox.setWindowTitle("已破出的密码")
        gridLayout = QGridLayout(messagebox)

        table_view = QTableView(messagebox)
        table_view.setStyle(self.style())
        bt1 = QPushButton("导出密码到桌面", messagebox)
        bt2 = QPushButton("关闭", messagebox)
        messagebox.setFixedSize(QSize(500, 500))

        gridLayout.addWidget(table_view, 0, 0, 1, 3)
        gridLayout.addWidget(bt1, 1, 1, 1, 1)
        gridLayout.addWidget(bt2, 1, 2, 1, 1)

        result_list = []

        def tmp_cancel(clicked):
            messagebox.close()

        def export_password(clicked):
            desktop = Utils.get_desktop_path()
            output_path = os.path.join(desktop, "破出的wifi密码.txt")
            with open(output_path, "w", encoding="utf-8") as wf:
                for res in result_list:
                    wf.write(f"{res[0]}   {res[1]}\n")
                QMessageBox.information(self, "导出密码", "导出成功，请到桌面查看“破出的wifi密码.txt”文档")

        bt1.clicked.connect(export_password)
        bt2.clicked.connect(tmp_cancel)

        model = QStandardItemModel()
        table_view.setModel(model)

        model.setColumnCount(2)
        model.setHeaderData(0, Qt.Horizontal, f"信号名称")  # 设置新列的标题
        model.setHeaderData(1, Qt.Horizontal, f"信号密码")  # 设置新列的标题
        table_view.horizontalHeader().setSectionResizeMode(PySide6.QtWidgets.QHeaderView.Stretch)
        try:
            with open(f"{os.getcwd()}/bin/John the Ripper/john.pot", "r") as wf:
                while True:
                    line = wf.readline()
                    if not line:
                        break
                    if result := re.match("^[$](.*?)[$](.*?)#.*:(.+?)$", line):
                        result_list.append((result.groups()[1], result.groups()[2]))
                        newRow = [QStandardItem(result.groups()[1]), QStandardItem(result.groups()[2])]
                        model.appendRow(newRow)
        except FileNotFoundError:
            pass

        messagebox.exec()

    def on_movie_frame_changed(self):
        for btn in self.movie_btns:
            btn.setIcon(self.loading_movie.currentPixmap())
        self.refresh()
