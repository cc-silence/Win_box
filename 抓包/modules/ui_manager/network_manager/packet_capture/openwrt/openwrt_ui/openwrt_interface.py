import time

from PyInstaller.utils.hooks import qt
from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QIcon, QCursor
from PySide6.QtWidgets import (QWidget, QMessageBox,
                               QVBoxLayout, QTabWidget, QFrame, QComboBox, QPushButton, QLabel,
                               QSpinBox, QHBoxLayout, QGridLayout, QTabBar, QSplitter, QDialog)

from message import Message
from mlib import get_app
from mlib.ssh_utils import SSHClientWarp
from mlib.widgets.tool_group_box import ToolGroupBoxBar, ToolGroupBox
from modules.ui_manager.network_manager.packet_capture.openwrt.core.crack_password.coer import OpenwrtWiFiPasswordTester
from modules.ui_manager.network_manager.packet_capture.openwrt.core.crack_password.env_check import \
    OpenwrtCrackPasswordEnvironmentCheckJob
from modules.ui_manager.network_manager.packet_capture.openwrt.core.pmkid import OpenwrtPmkidEnvironmentCheckJob, \
    OpenwrtGlobalPacketCaptureJob, OpenwrtFilterPacketCaptureJob
from modules.ui_manager.network_manager.packet_capture.openwrt.core.reaver import OpenwrtReaverEnvironmentCheckJob
from modules.ui_manager.network_manager.packet_capture.openwrt.core.reaver import ReaverInterface, ReaverJob, \
    ReaverContext, GridLayout
from modules.ui_manager.network_manager.packet_capture.openwrt.core.tcpdump import OpenwrtTcpdumpEnvironmentCheckJob
from modules.ui_manager.network_manager.packet_capture.openwrt.core.tcpdump import FilterTcpdumpPacketCaptureJob
from modules.ui_manager.network_manager.packet_capture.openwrt.core.wifi_scan import \
    OpenwrtWifiScanEnvironmentCheckJob, OpenwrtWifiScanInterface
from modules.ui_manager.network_manager.packet_capture.openwrt.openwrt_ui.interface_base import \
    OpenwrtPacketCaptureInterfaceBase, JobButtonMap
from modules.ui_manager.network_manager.packet_capture.openwrt.openwrt_ui.interface_settings import OpenwrtPmkidSettings
from modules.ui_manager.network_manager.packet_capture.openwrt.openwrt_ui.openwrt_widgets import OpenwrtGlobalWifiTree, \
    OpenwrtWifiTree
from modules.ui_manager.network_manager.packet_capture.joblib import JobPool, ReportType
from modules.ui_manager.network_manager.packet_capture.openwrt.core.wifi_scan import OpenwrtWifiScanJob
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_clean import JobPoolCleanAction
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_init import JobPoolInitAction
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage
from modules.ui_manager.network_manager.packet_capture.openwrt.public.context import OPCContext


class _JobPool(JobPool):
    context: OPCContext

    def __init__(self, context: OPCContext, parent=None):
        super().__init__(context, 1, parent)
        self.set_init(JobPoolInitAction())
        self.set_clean(JobPoolCleanAction())


# 信号扫描
class _WifiScanJobPool(_JobPool):
    def __init__(self, context: OPCContext, parent=None):
        super().__init__(context, parent)
        self.job1 = OpenwrtWifiScanEnvironmentCheckJob(context)
        self.job2 = OpenwrtWifiScanJob(context)
        self.jobs.append(self.job1)
        self.jobs.append(self.job2)


# 猜密码功能去掉
class _CrackWifiPassword(_JobPool):
    def __init__(self, context: OPCContext, parent=None):
        super().__init__(context, parent)
        self.job1 = OpenwrtCrackPasswordEnvironmentCheckJob(context)
        self.job2 = OpenwrtWiFiPasswordTester(context)
        self.jobs.append(self.job1)
        self.jobs.append(self.job2)


"""Pmkid抓包"""


# 全局抓包
class _GlobalPmkidPacketCaptureJobPool(_JobPool):
    def __init__(self, context, parent=None):
        super(_GlobalPmkidPacketCaptureJobPool, self).__init__(context, parent)

        self.job1 = OpenwrtPmkidEnvironmentCheckJob(context)
        self.job2 = OpenwrtWifiScanJob(context)
        self.job3 = OpenwrtGlobalPacketCaptureJob(context)
        self.jobs.append(self.job1)
        self.jobs.append(self.job2)
        self.jobs.append(self.job3)


# 过滤抓包
class _FilterPmkidPacketCaptureJobPool(_JobPool):
    def __init__(self, context: OPCContext, parent=None):
        super(_FilterPmkidPacketCaptureJobPool, self).__init__(context, parent)

        self.job1 = OpenwrtPmkidEnvironmentCheckJob(context)
        self.job2 = OpenwrtFilterPacketCaptureJob(context)
        self.jobs.append(self.job1)
        self.jobs.append(self.job2)


"""常规抓包"""


class _FilterTcpdumpPacketCaptureJobPool(_JobPool):
    def __init__(self, context: OPCContext, parent=None):
        super().__init__(context, parent)
        self.job1 = OpenwrtTcpdumpEnvironmentCheckJob(context)
        self.job2 = FilterTcpdumpPacketCaptureJob(context)
        self.jobs.append(self.job1)
        self.jobs.append(self.job2)


class _SecondReaverJobPool(_JobPool):
    def __init__(self, context: OPCContext, parent=None):
        super().__init__(context, parent)
        self.job1 = OpenwrtReaverEnvironmentCheckJob(context)

        self.job2 = ReaverJob(context, ReaverContext())
        self.jobs.append(self.job1)
        self.jobs.append(self.job2)

    def set_pin_wheel(self, wheel):
        self.job2.reaver_context.wheel = wheel


class OpenwrtPacketCaptureInterface(OpenwrtPacketCaptureInterfaceBase):
    """基类 - 包含所有共性功能"""

    name = "WiFi抓包"

    class Mode:
        GlobalPacketCaptureMode = "全局自动"
        FilterPacketCaptureMode = "手动过滤"

    class Band:
        Band_2_4G = '2.4G'
        Band_5_0G = '5.0G'

    GlobalPacketCaptureMode = Mode.GlobalPacketCaptureMode
    FilterPacketCaptureMode = Mode.FilterPacketCaptureMode
    Band_2_4G = Band.Band_2_4G
    Band_5_0G = Band.Band_5_0G

    def __init__(self, context: OPCContext, parent=None):
        super().__init__(context, parent)

        # 初始化任务池
        self.init_job_pools()

        self.reaver_interface = None
        self.scan_time_interface = None
        self.capture_package_interface = None
        self.setup_ui()
        self.slots()

        # 初始化按钮映射
        self.init_job_button_maps()

        # 连接信号
        for pool in self.job_button_maps:
            pool.finished.connect(self.on_pool_finished)

    def init_job_pools(self):
        """子类需要重写此方法来初始化特定的任务池"""
        pass

    def init_job_button_maps(self):
        """子类需要重写此方法来初始化按钮映射"""
        self.job_button_maps = {}

    def set_header(self, header):
        if header is not None and not header.inherits('QWidget'):
            raise TypeError("set_status_bar_header 参数 widget 必须是一个QWidget的实例")
        hlayout: QHBoxLayout = self.header_layout
        count = hlayout.count()
        if count >= 1:
            item = hlayout.itemAt(0)
            hlayout.removeItem(item)
        if header is not None:
            hlayout.insertWidget(0, header)
        hlayout.setContentsMargins(0, 0, 0, 0)

    def header(self):
        hlayout: QHBoxLayout = self.header_layout
        count = hlayout.count()
        if count >= 1:
            item = hlayout.itemAt(0)
            return item.widget()
        return None

    def destroy_header(self):
        progress_bar = self.header()
        self.set_header(None)
        if progress_bar:
            progress_bar.hide()
            progress_bar.deleteLater()

    def create_container(self, splitter):
        self.ssh_state_label = QLabel("你尚未登录路由器，请在抓包设置页面登录后回到此页面。", self)
        self.ssh_state_label.setStyleSheet("""
color: #000000;
background: #ffff00;
        """)
        self.ssh_state_label.setAlignment(Qt.AlignCenter)
        self.ssh_state_label.setHidden(True)
        self.vlayout.insertWidget(0, self.ssh_state_label)

        container = QFrame(splitter)
        self.vbox = QVBoxLayout(container)
        self.vbox.setContentsMargins(0, 0, 0, 0)
        self.wifi_tree = OpenwrtGlobalWifiTree(self.context, container)
        self.vbox.addWidget(self.wifi_tree)
        self.header_layout = QHBoxLayout()
        self.header_layout.setContentsMargins(0, 0, 0, 0)
        self.vbox.addLayout(self.header_layout)
        return container

    def create_tool_bar(self, orientation):
        """子类需要重写此方法来创建特定的工具栏"""
        tool_bar = ToolGroupBoxBar(orientation, self)

        # 抓包模式切换
        self.mode_group = ToolGroupBox(orientation, self)
        self.mode_group.setTitle('模式')
        self.mode_combo_box = QComboBox(self.mode_group)
        self.mode_combo_box.addItems([self.GlobalPacketCaptureMode, self.FilterPacketCaptureMode])
        self.mode_group.add_widget(self.mode_combo_box)
        tool_bar.add_widget(self.mode_group)

        # 抓包频段切换
        self.packet_band_group = ToolGroupBox(orientation, self)
        self.packet_band_group.setTitle("频段")
        self.packet_band_combo_box = QComboBox(self.mode_group)
        self.packet_band_combo_box.addItems([self.Band_2_4G, self.Band_5_0G])
        self.packet_band_group.add_widget(self.packet_band_combo_box)
        tool_bar.add_widget(self.packet_band_group)

        # 信号扫描动作
        self.scan_wifi_action_group = ToolGroupBox(orientation, self)
        self.scan_wifi_action_group.setTitle("信号扫描")

        # hbox = QHBoxLayout()
        # signal_scan_time_label = QLabel("扫描时间")
        # self.signal_scan_time = QSpinBox()
        # self.signal_scan_time.setRange(5, 120)
        # self.signal_scan_time.setSuffix('秒')
        # self.signal_scan_time.setToolTip('信号扫描时长，\n'
        #                                  '扫描信号时会扫描设置的时长，\n'
        #                                  '范围是:5-120')
        # hbox.addWidget(signal_scan_time_label)
        # hbox.addWidget(self.signal_scan_time)
        # self.scan_wifi_action_group.add_layout(hbox)

        scan_wifi_vbox = QHBoxLayout()
        self.scan_wifi_btn = QPushButton("开始扫描")
        self.scan_wifi_setting_button = QPushButton()
        self.scan_wifi_setting_button.setIcon(QIcon(":/icons/images/icons/icons8-clock.svg"))
        self.scan_wifi_setting_button.setIconSize(QSize(23, 23))
        self.scan_wifi_setting_button.setStyleSheet("""QPushButton{border-radius: 30px;border: none}""")
        scan_wifi_vbox.addWidget(self.scan_wifi_btn, stretch=3)
        scan_wifi_vbox.addWidget(self.scan_wifi_setting_button, stretch=1)
        self.scan_wifi_action_group.add_layout(scan_wifi_vbox)
        tool_bar.add_widget(self.scan_wifi_action_group)

        return tool_bar

    def slots(self):
        """基础信号槽连接"""
        cfg = get_app().config_manager['network_manager']
        cfg.value_changed.connect(self.on_config_prop_change)

        # 模式切换
        self.mode_combo_box.currentTextChanged.connect(self.switch_mode)
        self.packet_band_combo_box.currentTextChanged.connect(self.switch_band)

        # 扫描
        self.scan_wifi_btn.clicked.connect(self.start_scan_wifi)
        self.scan_wifi_setting_button.clicked.connect(self.open_scan_wifi_interface)
        self.loading_movie.frameChanged.connect(self.update_movie_buttons)
        self.mode_combo_box.setCurrentText(self.FilterPacketCaptureMode)
        self.packet_band_combo_box.setCurrentText(self.Band_2_4G)

        self.context.q_object.ssh_changed.connect(self.ssh_change)
        self.ssh_change(self.context.ssh_warp)

    def open_scan_wifi_interface(self):
        self.scan_time_interface = OpenwrtWifiScanInterface(self.context, self)
        self.scan_time_interface.finished.connect(self.on_pool_finished)
        self.scan_time_interface.finished.connect(lambda: setattr(self, 'scan_wifi_interface', None))
        self.disable_tool(self.tool_bar.widgets())
        self.scan_time_interface.show()

    def clear_interface(self):
        self.context.wifi_table.clear()

        msg = dict(
            type=PCMessage.CreateTreeItems,
            data=self.context.wifi_table
        )
        self.context.send_message(msg, PCMessage.UpdateInterface)

    def reset_data(self):
        """因为界面切换的时候，绑定数据变化了，但是界面数据没有变化，导致出现错误"""
        self.packet_band_combo_box.setCurrentText(self.Band_2_4G)
        self.clear_interface()

    def start_scan_wifi(self):
        if self.context.jobs:
            return
        if self.scan_wifi_job_pool.status == JobPool.JPStatus.Stop:
            self.disable_tool(self.tool_bar.widgets(self.scan_wifi_action_group))
            self.scan_wifi_job_pool.start()
        else:
            self.context.report(ReportType.Warning, '当前任务已经运行，请先停止任务后再试！')

    def stop_scan_wifi(self):
        if self.scan_wifi_job_pool.status != JobPool.JPStatus.Stop:
            self.enable_tool(self.tool_bar.widgets())
            self.scan_wifi_job_pool.stop()
            self.scan_wifi_job_pool.wait()
        else:
            self.context.report(ReportType.Info, '没有需要停止的任务')

    def switch_mode(self, mode):
        """切换抓包模式：全局、过滤"""
        functions = self.context.functions
        if mode == self.GlobalPacketCaptureMode:
            self.scan_wifi_action_group.setHidden(True)
            self.wifi_tree.set_tree_type(OpenwrtWifiTree.TreeType.Global)
            self.packet_band_group.setHidden(True)
            self.context.worker_band = self.Band_2_4G
        elif mode == self.FilterPacketCaptureMode:
            self.scan_wifi_action_group.setHidden(False)
            self.packet_band_group.setHidden(False)
            self.switch_band(self.packet_band_combo_box.currentText())
            self.wifi_tree.set_tree_type(OpenwrtWifiTree.TreeType.Filter)
        else:
            raise ValueError("仅支持：['全局', '过滤'] 不支持：{}".format(mode))

        # 子类特定的模式切换逻辑
        self.on_mode_switch(mode)

    def on_mode_switch(self, mode):
        """子类重写此方法来处理特定的模式切换逻辑"""
        pass

    def switch_band(self, band):
        """切换频段：2.4G、5.0G"""
        if band not in self.context.support_bands:
            self.context.report(ReportType.Error, f"你的路由器不支持{band}频段！")
            self.packet_band_combo_box.setCurrentText(self.context.support_bands[0])
            return
        self.context.worker_band = band
        self.on_band_switch(band)

    def on_band_switch(self, band):
        """子类重写此方法来处理特定的频段切换逻辑"""
        pass

    def disable_tool(self, widgets=None):
        self.mode_group.setDisabled(True)
        self.packet_band_group.setDisabled(True)
        if widgets:
            for widget in widgets:
                widget.setDisabled(True)

    def enable_tool(self, widgets=None):
        self.mode_group.setEnabled(True)
        self.packet_band_group.setEnabled(True)
        if widgets:
            for widget in widgets:
                widget.setEnabled(True)
        self.switch_mode(self.mode_combo_box.currentText())
        self.switch_band(self.packet_band_combo_box.currentText())
        self.on_tool_enabled()

    def on_tool_enabled(self):
        """子类重写此方法来处理工具启用后的特定逻辑"""
        pass

    def on_pool_finished(self):
        """任务池结束时执行，确保按钮的禁用和启用正常"""
        self.enable_tool(self.get_all_action_widgets())

    def get_all_action_widgets(self):
        """子类重写此方法返回所有需要管理的控件"""
        return self.tool_bar.widgets()

    def update_wifi_use_state(self, use_captured=True):
        wifi_table = self.context.wifi_table
        count = len(wifi_table)
        use_count = 0
        captured_count = 0
        wps_count = 0

        for bssid, wifi in wifi_table.items():
            if not wifi['use']:
                continue
            use_count += 1
            if wifi['wps'] and not wifi['wps_locked']:
                wps_count += 1
            if use_captured and wifi['captured']:
                captured_count += 1

        return count, use_count, captured_count, wps_count

    def on_config_prop_change(self, key: str, value):
        if key == 'pmkid.openwrt.scan_time' and self.scan_time_interface:
            self.scan_time_interface.signal_scan_time.blockSignals(True)
            self.scan_time_interface.signal_scan_time.setValue(value)
            self.scan_time_interface.signal_scan_time.blockSignals(False)

    def on_post_message(self, msg, msg_type: PCMessage):
        if msg_type == PCMessage.JobStart:
            pass
        elif msg_type == PCMessage.JobStop:
            pass
        elif msg_type == PCMessage.PoolStart:
            pool = msg
            job_button_map: JobButtonMap = self.job_button_maps.get(pool)
            if job_button_map:
                button = job_button_map.button
                text = job_button_map.stop_name
                slot = job_button_map.stop_slot
                button.disconnect(self)
                button.setText(text)
                button.clicked.connect(slot)
                self.add_movie_button(button)
            self.console.clear()
            self.console.move_to_end()
        elif msg_type == PCMessage.PoolStop:
            pool = msg
            job_button_map: JobButtonMap = self.job_button_maps.get(pool)
            if job_button_map:
                button = job_button_map.button
                text = job_button_map.start_name
                slot = job_button_map.start_slot
                button.disconnect(self)
                button.setText(text)
                button.clicked.connect(slot)
                self.remove_movie_button(button)
        elif msg_type == PCMessage.UpdateInterface:
            mtype = msg['type']
            data = msg['data']
            if mtype == PCMessage.CreateTreeItems:
                self.wifi_tree.clear()
                self.wifi_tree.items_by_table(data)
            elif mtype == PCMessage.UpdateTreeItems:
                self.wifi_tree.items_by_table(data)
        else:
            super().on_post_message(msg, msg_type)

    def add_movie_button(self, button):
        self.movie_btns.append(button)
        self.loading_movie.start()

    def remove_movie_button(self, button, icon=None):
        button.setIcon(QIcon() if icon is None else icon)
        self.loading_movie.stop()
        if button in self.movie_btns:
            self.movie_btns.remove(button)

    def update_movie_buttons(self):
        for btn in self.movie_btns:
            btn.setIcon(self.loading_movie.currentPixmap())
        self.refresh()

    def set_context(self, context: OPCContext):
        """每当切换到当前界面的时候应当设置Context以防止上下文中某些数据不正确"""
        super().set_context(context)

    def on_page_change(self, page):
        if page != self:
            if hasattr(self, 'reaver_interface') and self.reaver_interface:
                self.reaver_interface.stop()

    def ssh_change(self, ssh: SSHClientWarp):
        self.setEnabled(bool(ssh.active))
        self.ssh_state_label.setHidden(bool(ssh.active))


class OpenwrtCapturePackageInterface(QDialog):

    def __init__(self, context: OPCContext, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置抓包时间")
        self.context = context

        self.setup_ui()
        self.slots()

    def setup_ui(self):
        self.ok_btn = QPushButton("确认")
        vbox = QVBoxLayout()
        hbox = QHBoxLayout()
        gpc_time_label = QLabel("抓包时间")
        self.gpc_time = QSpinBox()
        self.gpc_time.setRange(0, 3600)
        self.gpc_time.setSuffix('秒')
        self.gpc_time.setToolTip('在指定秒数内如果没有抓到任何包则停止抓包，\n'
                                 '范围是：1-3600，设置为0则不自动停止')
        hbox.addWidget(gpc_time_label)
        hbox.addWidget(self.gpc_time)
        vbox.addLayout(hbox)
        vbox.addWidget(self.ok_btn)
        self.setLayout(vbox)

    def slots(self):
        self.ok_btn.clicked.connect(self.close)
        self.gpc_time.setValue(self.context.auto_finish)
        self.gpc_time.valueChanged.connect(lambda v: setattr(self.context, 'auto_finish', v))


class OpenWrtCapturePackageMode(OpenwrtPacketCaptureInterface):
    name = "常规抓包"

    def __init__(self, context: OPCContext, parent=None):
        """pin功能默认攻击轮数"""
        super().__init__(context, parent)  # 调用父类初始化（包括 init_job_pools、setup_ui 等）
        self.pin_wheel_value = 1  # 默认攻击轮数为1，范围1-20

    def init_job_pools(self):
        """子类需要重写此方法来初始化特定的任务池"""
        # 扫描任务池
        self.scan_wifi_job_pool = _WifiScanJobPool(self.context)
        # 秒Pin任务池
        self.second_reaver_pool = _SecondReaverJobPool(self.context)

        # 全局抓包任务池
        self.pmkid_global_packet_job_pool = _GlobalPmkidPacketCaptureJobPool(self.context)
        # 过滤抓包任务池
        self.pmkid_filter_packet_job_pool = _FilterPmkidPacketCaptureJobPool(self.context)

        self.tcpdump_filter_packet_job_pool = _FilterTcpdumpPacketCaptureJobPool(self.context)
        # 常规抓包任务池
        # 猜密码功能去掉
        self.crack_wifi_password_job_pool = _CrackWifiPassword(self.context)

    def init_job_button_maps(self):
        self.job_button_maps = {
            self.pmkid_global_packet_job_pool: JobButtonMap(
                self.pmkid_global_packet_btn,
                '开始Pmkid抓包', '停止Pmkid抓包',
                self.start_pmkid_global_packet,
                self.stop_pmkid_global_packet
            ),
            self.scan_wifi_job_pool: JobButtonMap(
                self.scan_wifi_btn,
                '开始扫描', '停止扫描',
                self.start_scan_wifi,
                self.stop_scan_wifi
            ),
            self.pmkid_filter_packet_job_pool: JobButtonMap(
                self.pmkid_filter_packet_btn,
                '开始Pmkid抓包', '停止Pmkid抓包',
                self.start_pmkid_filter_packet,
                self.stop_pmkid_filter_packet
            ),
            self.second_reaver_pool: JobButtonMap(
                self.second_pin_btn,
                '开始秒Pin', '停止秒Pin',
                self.start_second_pin,
                self.stop_second_pin
            ),
            self.tcpdump_filter_packet_job_pool: JobButtonMap(
                self.tcpdump_filter_packet_btn,
                '开始常規抓包', '停止常規抓包',
                self.start_tcpdump_filter_packet,
                self.stop_tcpdump_filter_packet
            ),
            # 猜密码功能去掉
            self.crack_wifi_password_job_pool: JobButtonMap(
                self.crack_wifi_password_btn,
                '开始猜密码', '停止猜密码',
                self.start_crack_wifi_password,
                self.stop_crack_filter_packet
            )
        }

    def create_tool_bar(self, orientation):
        """创建常规抓包专用工具栏"""
        tool_bar = super().create_tool_bar(orientation)

        # 全局抓包动作组
        # PMK全局抓包动作组
        self.global_packet_action_group = ToolGroupBox(orientation, self)
        self.global_packet_action_group.setTitle("抓包动作")

        hbox = QHBoxLayout()
        gpc_time_label = QLabel("抓包时间")
        self.gpc_time = QSpinBox()
        self.gpc_time.setRange(0, 3600)
        self.gpc_time.setSuffix('秒')
        self.gpc_time.setToolTip('在指定秒数内如果没有抓到任何包则停止抓包，\n'
                                 '范围是：1-3600，设置为0则不自动停止')
        hbox.addWidget(gpc_time_label)
        hbox.addWidget(self.gpc_time)
        self.global_packet_action_group.add_layout(hbox)

        self.pmkid_global_packet_btn = QPushButton("开始Pmkid抓包")
        self.global_packet_action_group.add_widget(self.pmkid_global_packet_btn)
        tool_bar.add_widget(self.global_packet_action_group)

        # 常规抓包动作组------------------------------
        self.tcpdump_filter_packet_action_group = ToolGroupBox(orientation, self)
        self.tcpdump_filter_packet_action_group.setTitle("常规抓包")

        # 常规抓包
        self.tcpdump_filter_packet_hbox = QHBoxLayout()
        self.tcpdump_filter_packet_btn = QPushButton("开始常规抓包")

        self.tcpdump_filter_packet_setting_button = QPushButton()
        self.tcpdump_filter_packet_setting_button.setIcon(QIcon(":/icons/images/icons/icons8-clock.svg"))
        self.tcpdump_filter_packet_setting_button.setIconSize(QSize(23, 23))
        self.tcpdump_filter_packet_setting_button.setStyleSheet("""QPushButton{border-radius: 30px;border: none}""")

        self.tcpdump_filter_packet_hbox.addWidget(self.tcpdump_filter_packet_btn, stretch=3)
        self.tcpdump_filter_packet_hbox.addWidget(self.tcpdump_filter_packet_setting_button, stretch=1)
        self.tcpdump_filter_packet_action_group.add_layout(self.tcpdump_filter_packet_hbox)
        tool_bar.add_widget(self.tcpdump_filter_packet_action_group)

        # Pmkid动作组------------------------------
        self.pmkid_filter_packet_action_group = ToolGroupBox(orientation, self)
        self.pmkid_filter_packet_action_group.setTitle("Pmkid抓包")

        # Pmkid抓包
        self.pmkid_filter_packet_hbox = QHBoxLayout()
        self.pmkid_filter_packet_btn = QPushButton("开始Pmkid抓包")

        self.pmkid_filter_packet_setting_button = QPushButton()
        self.pmkid_filter_packet_setting_button.setIcon(QIcon(":/icons/images/icons/icons8-clock.svg"))
        self.pmkid_filter_packet_setting_button.setIconSize(QSize(23, 23))
        self.pmkid_filter_packet_setting_button.setStyleSheet("""QPushButton{border-radius: 30px;border: none}""")

        self.pmkid_filter_packet_hbox.addWidget(self.pmkid_filter_packet_btn, stretch=3)
        self.pmkid_filter_packet_hbox.addWidget(self.pmkid_filter_packet_setting_button, stretch=1)
        self.pmkid_filter_packet_action_group.add_layout(self.pmkid_filter_packet_hbox)
        tool_bar.add_widget(self.pmkid_filter_packet_action_group)

        # 猜密码功能去掉
        # 猜密码动作组------------------------------
        self.crack_wifi_passord_group = ToolGroupBox(orientation, self)
        self.crack_wifi_passord_group.setTitle("猜密码")

        # 猜密码方式
        self.crack_wifi_password_btn = QPushButton("开始猜密码")
        self.crack_wifi_passord_group.add_widget(self.crack_wifi_password_btn)
        tool_bar.add_widget(self.crack_wifi_passord_group)

        # Pin动作组------------------------------------------------
        self.filter_pin_action_group = ToolGroupBox(orientation, self)
        self.filter_pin_action_group.setTitle("Pin破解")

        # grid = GridLayout(QGridLayout())
        # pin_time_label = QLabel("攻击时间")
        # self.pin_time = QSpinBox()
        # self.pin_time.setRange(0, 3600)
        # self.pin_time.setSuffix('秒')
        # self.pin_time.setToolTip('在指定时间内没有Pin出信号则跳过当前信号攻击下一个信号，\n'
        #                          '范围是：1-3600，设置为0则不自动停止')
        # grid.add_widget(pin_time_label)
        # grid.add_widget(self.pin_time)
        #
        # # 攻击轮数
        # pin_wheel_label = QLabel("攻击轮数", self)
        # self.pin_wheel = QSpinBox(self)
        # self.pin_wheel.setRange(1, 20)
        # self.pin_wheel.setValue(1)
        # self.pin_wheel.setSuffix("轮")
        # self.pin_wheel.setToolTip('攻击失败尝试攻击的次数，\n'
        #                           '范围是：1-20')
        # grid.row()
        # grid.add_widget(pin_wheel_label)
        # grid.add_widget(self.pin_wheel)
        # self.filter_pin_action_group.add_layout(grid.grid)

        # 开始秒Pin
        self.second_pin_hbox = QHBoxLayout()
        self.second_pin_btn = QPushButton("开始秒Pin")
        self.filter_pin_action_group.add_widget(self.second_pin_btn)

        self.pin_btn = QPushButton()
        self.pin_btn.setIcon(QIcon(":/icons/images/icons/icon_settings.png"))
        self.pin_btn.setIconSize(QSize(23, 23))
        self.pin_btn.setStyleSheet("""QPushButton{border-radius: 30px;border: none}""")

        self.second_pin_hbox.addWidget(self.second_pin_btn, stretch=3)
        self.second_pin_hbox.addWidget(self.pin_btn, stretch=1)
        self.filter_pin_action_group.add_layout(self.second_pin_hbox)
        tool_bar.add_widget(self.filter_pin_action_group)

        return tool_bar

    def slots(self):
        """抓包特定的信号槽连接"""
        super().slots()

        # PMK全局抓包
        self.pmkid_global_packet_btn.clicked.connect(self.start_pmkid_global_packet)
        # PMK过滤抓包
        self.pmkid_filter_packet_btn.clicked.connect(self.start_pmkid_filter_packet)

        self.tcpdump_filter_packet_setting_button.clicked.connect(self.open_capturePackage_interface)
        self.pmkid_filter_packet_setting_button.clicked.connect(self.open_capturePackage_interface)

        # 猜密码功能去掉
        self.crack_wifi_password_btn.clicked.connect(self.start_crack_wifi_password)

        # Pin破解
        self.second_pin_btn.clicked.connect(self.start_second_pin)
        self.pin_btn.clicked.connect(self.open_pin_interface)

        # 猜密码功能去掉
        # 猜密码破解
        self.crack_wifi_password_btn.clicked.connect(self.start_crack_wifi_password)

        # 常规抓包
        self.tcpdump_filter_packet_btn.clicked.connect(self.start_tcpdump_filter_packet)

    def on_mode_switch(self, mode):
        """常规抓包模式切换逻辑"""
        functions = self.context.functions
        if mode == self.GlobalPacketCaptureMode:
            # 猜密码功能去掉
            self.crack_wifi_passord_group.setHidden(True)
            self.filter_pin_action_group.setHidden(True)
            self.tcpdump_filter_packet_action_group.setHidden(True)
            self.pmkid_filter_packet_action_group.setHidden(True)
            self.global_packet_action_group.setVisible(True and functions.pmkid)
        elif mode == self.FilterPacketCaptureMode:
            # 猜密码功能去掉
            self.crack_wifi_passord_group.setVisible(True and functions.tcpdump)

            self.filter_pin_action_group.setVisible(True and functions.reaver)
            self.pmkid_filter_packet_action_group.setVisible(True and functions.pmkid)
            self.tcpdump_filter_packet_action_group.setVisible(True and functions.tcpdump)
            self.global_packet_action_group.setHidden(True)

    def on_tool_enabled(self):
        """常规抓包工具启用逻辑"""
        # 猜密码功能去掉
        if not self.context.depends.tcpdump:
            self.crack_wifi_password_btn.setEnabled(False)
        """Pin工具启用逻辑"""
        if not self.context.depends.reaver:
            self.pin_btn.setEnabled(False)
            self.second_pin_btn.setEnabled(False)
        """PMKID工具启用逻辑"""
        if not self.context.depends.pmkid:
            self.pmkid_global_packet_btn.setEnabled(False)
            self.pmkid_filter_packet_btn.setEnabled(False)

    def get_all_action_widgets(self):
        """返回常规抓包所有控件"""
        return [
            # 猜密码功能去掉
            *self.crack_wifi_passord_group.widgets(),
            *self.tool_bar.widgets(),
            *self.tcpdump_filter_packet_action_group.widgets(),
            *self.pmkid_filter_packet_action_group.widgets(),
            *self.global_packet_action_group.widgets(),
            *self.tool_bar.widgets(),
            *self.filter_pin_action_group.widgets(),
            *self.tool_bar.widgets()]

    def on_config_prop_change(self, key: str, value):
        super().on_config_prop_change(key, value)
        # 猜密码功能去掉
        if key.startswith('pmkid.openwrt.depends'):
            if key == 'pmkid.openwrt.depends.tcpdump':
                self.crack_wifi_password_btn.setEnabled(bool(value))
        elif key == 'pmkid.openwrt.auto_finish':
            self.pc_time.blockSignals(True)
            self.pc_time.setValue(value)
            self.pc_time.blockSignals(False)
        if key.startswith('pmkid.openwrt.depends'):
            if key == 'pmkid.openwrt.depends.reaver':
                self.pin_btn.setEnabled(bool(value))
                self.second_pin_btn.setEnabled(bool(value))
        elif key == 'pmkid.openwrt.pin_auto_finish':
            self.pin_time.blockSignals(True)
            self.pin_time.setValue(value)
            self.pin_time.blockSignals(False)
        if key.startswith('pmkid.openwrt.depends'):
            if key == 'pmkid.openwrt.depends.pmkid':
                self.pmkid_global_packet_btn.setEnabled(bool(value))
                self.pmkid_filter_packet_btn.setEnabled(bool(value))
        elif key.startswith('pmkid.openwrt.functions'):
            self.switch_mode(self.mode_combo_box.currentText())
        elif key == 'pmkid.openwrt.auto_finish':
            self.capture_package_interface.gpc_time.blockSignals(True)
            self.capture_package_interface.gpc_time.setValue(value)
            self.capture_package_interface.gpc_time.blockSignals(False)
            self.capture_package_interface.pc_time.blockSignals(True)
            self.scan_time_interface.pc_time.setValue(value)
            self.scan_time_interface.pc_time.blockSignals(False)

        # 新添加：处理 pin_wheel 配置变化
        elif key == 'pmkid.openwrt.pin_wheel':
            try:
                int_value = int(value)  # 确保是整数
            except ValueError:
                int_value = 1  # 无效值 fallback 到默认
            # Clamp 到1-20
            self.pin_wheel_value = max(min(int_value, 20), 1)

    # 猜密码功能去掉
    # ——————————————————————————————————————————————————————————————————————————————————
    def start_crack_wifi_password(self):
        if self.context.jobs:
            return
        if self.crack_wifi_password_job_pool.status == JobPool.JPStatus.Stop:
            count, use_count, captured_count, wps_count = self.update_wifi_use_state()

            if count == 0 or use_count == 0:
                if count == 0:
                    msg = '检测到还没有扫描wifi，请先开始扫描'
                else:
                    msg = 'wifi列表中没有wifi信号，或没有勾选想要抓取的wifi'
                Message.error(msg, self)
                return

            if captured_count:
                msg = '选择的wifi中存在已经抓获的wifi或破解了密码,请问还要继续吗?'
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

            group = self.crack_wifi_passord_group
            self.disable_tool([*self.tool_bar.widgets(group), *group.widgets(self.crack_wifi_password_btn)])
            self.crack_wifi_password_job_pool.start()
        else:
            self.context.report(ReportType.Warning, '当前任务已经运行，请先停止任务后再试！')

    def stop_crack_filter_packet(self):
        self.crack_wifi_password_btn.setText("正在暂停..")
        self.context.info("正在停止....")
        time.sleep(1)
        if self.crack_wifi_password_job_pool.status != JobPool.JPStatus.Stop:
            self.context.info("正在停止....")
            group = self.crack_wifi_passord_group
            self.crack_wifi_password_job_pool.stop()
            self.crack_wifi_password_job_pool.wait()
            self.enable_tool([*self.tool_bar.widgets(), *group.widgets(self.crack_wifi_password_btn)])
        else:
            self.context.report(ReportType.Info, '没有需要停止的任务')
    # ——————————————————————————————————————————————————————————————————————————————————

    def open_pin_interface(self):
        self.reaver_interface = ReaverInterface(self.context, self)
        self.reaver_interface.finished.connect(self.on_pool_finished)
        self.reaver_interface.finished.connect(lambda: setattr(self, 'reaver_interface', None))
        self.disable_tool(self.tool_bar.widgets())
        self.reaver_interface.show()

    def open_capturePackage_interface(self):
        self.capture_package_interface = OpenwrtCapturePackageInterface(self.context, self)
        self.capture_package_interface.finished.connect(self.on_pool_finished)
        self.capture_package_interface.finished.connect(lambda: setattr(self, 'capturePackage_interface', None))
        self.disable_tool(self.tool_bar.widgets())
        self.capture_package_interface.show()

    def on_band_switch(self, band):
        """PMKID频段切换逻辑"""
        if band == self.Band_2_4G:
            self.pmkid_filter_packet_btn.setEnabled(True)
        elif band == self.Band_5_0G:
            self.pmkid_filter_packet_btn.setDisabled(True)

    def start_pmkid_global_packet(self):
        if self.context.jobs:
            return
        if self.pmkid_global_packet_job_pool.status == JobPool.JPStatus.Stop:
            self.disable_tool()
            self.pmkid_global_packet_job_pool.start()
        else:
            self.context.report(ReportType.Warning, '当前任务已经运行，请先停止任务后再试！')

    def stop_pmkid_global_packet(self):
        if self.pmkid_global_packet_job_pool.status != JobPool.JPStatus.Stop:
            self.enable_tool()
            self.pmkid_global_packet_job_pool.stop()
            self.pmkid_global_packet_job_pool.wait()
        else:
            self.context.report(ReportType.Info, '没有需要停止的任务')

    def start_pmkid_filter_packet(self):
        if self.context.jobs:
            return
        if self.pmkid_filter_packet_job_pool.status == JobPool.JPStatus.Stop:
            count, use_count, captured_count, wps_count = self.update_wifi_use_state()

            if count == 0 or use_count == 0:
                if count == 0:
                    msg = '检测到还没有扫描wifi，请先开始扫描'
                else:
                    msg = 'wifi列表中没有wifi信号，或没有勾选想要抓取的wifi'
                Message.error(msg, self)
                return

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

            group = self.pmkid_filter_packet_action_group
            self.disable_tool([*self.tool_bar.widgets(group), *group.widgets(self.pmkid_filter_packet_btn)])
            self.pmkid_filter_packet_job_pool.start()
        else:
            self.context.report(ReportType.Warning, '当前任务已经运行，请先停止任务后再试！')

    def stop_pmkid_filter_packet(self):
        if self.pmkid_filter_packet_job_pool.status != JobPool.JPStatus.Stop:
            group = self.pmkid_filter_packet_action_group
            self.enable_tool([*self.tool_bar.widgets(), *group.widgets(self.pmkid_filter_packet_btn)])
            self.pmkid_filter_packet_job_pool.stop()
            self.pmkid_filter_packet_job_pool.wait()
        else:
            self.context.report(ReportType.Info, '没有需要停止的任务')

    def start_second_pin(self):
        if self.context.jobs:
            return
        if self.second_reaver_pool.status == JobPool.JPStatus.Stop:
            count, use_count, captured_count, wps_count = self.update_wifi_use_state()

            if count == 0 or wps_count == 0:
                if count == 0:
                    msg = '检测到还没有扫描wifi，请先开始扫描'
                else:
                    msg = 'wifi列表中没有wifi信号，或没有勾选想要Pin的wifi'
                Message.error(msg, self)
                return

            for wifi in self.context.wifi_table.values():
                if wifi['use']:
                    wifi['captured'] = False

            msg = dict(
                type=PCMessage.UpdateTreeItems,
                data=self.context.wifi_table
            )
            self.context.send_message(msg, PCMessage.UpdateInterface)

            group = self.filter_pin_action_group
            self.disable_tool([*self.tool_bar.widgets(group), *group.widgets(self.second_pin_btn)])

            # 原来的方法
            # self.second_reaver_pool.set_pin_wheel(max(self.pin_wheel.value(), 1))
            # self.second_reaver_pool.start()

            # 启动任务
            self.second_reaver_pool.set_pin_wheel(max(self.pin_wheel_value, 1))
            self.second_reaver_pool.start()

        else:
            self.context.report(ReportType.Warning, '当前任务已经运行，请先停止任务后再试！')

    def stop_second_pin(self):
        if self.second_reaver_pool.status != JobPool.JPStatus.Stop:
            group = self.filter_pin_action_group
            self.enable_tool([*self.tool_bar.widgets(group), *group.widgets(self.second_pin_btn)])
            self.second_reaver_pool.stop()
            self.second_reaver_pool.wait()
        else:
            self.context.report(ReportType.Info, '没有需要停止的任务')

    def start_tcpdump_filter_packet(self):
        if self.context.jobs:
            return
        if self.tcpdump_filter_packet_job_pool.status == JobPool.JPStatus.Stop:
            count, use_count, captured_count, wps_count = self.update_wifi_use_state()

            if count == 0 or use_count == 0:
                if count == 0:
                    msg = '检测到还没有扫描wifi，请先开始扫描'
                else:
                    msg = 'wifi列表中没有wifi信号，或没有勾选想要抓取的wifi'
                Message.error(msg, self)
                return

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

            group = self.tcpdump_filter_packet_action_group
            self.disable_tool([*self.tool_bar.widgets(group), *group.widgets(self.tcpdump_filter_packet_btn)])
            self.tcpdump_filter_packet_job_pool.start()
        else:
            self.context.report(ReportType.Warning, '当前任务已经运行，请先停止任务后再试！')

    def stop_tcpdump_filter_packet(self):
        if self.tcpdump_filter_packet_job_pool.status != JobPool.JPStatus.Stop:
            group = self.tcpdump_filter_packet_action_group
            self.enable_tool([*self.tool_bar.widgets(), *group.widgets(self.tcpdump_filter_packet_btn)])
            self.tcpdump_filter_packet_job_pool.stop()
            self.tcpdump_filter_packet_job_pool.wait()
        else:
            self.context.report(ReportType.Info, '没有需要停止的任务')


class OpenwrtRouterPacketCaptureInterface(QWidget):
    page_changed = Signal(QWidget)

    def __init__(self, *args, **kwargs):
        super(OpenwrtRouterPacketCaptureInterface, self).__init__(*args, **kwargs)
        # 配置文件
        self.nm_cfg = get_app().config_manager.get_config('network_manager')

        self.context = OPCContext(self.nm_cfg)
        self.context.message = PCMessage()
        self.tabs = {}
        self.tabs["常规抓包"] = OpenWrtCapturePackageMode(self.context, self)
        self.tabs['抓包设置'] = OpenwrtPmkidSettings(self.context, self)

        self.setup_ui()
        self.slots()

    def closeEvent(self, event):
        self.tabs['抓包设置'].close()
        super().closeEvent(event)

    def setup_ui(self):
        self.hbox = QHBoxLayout(self)
        self.widget_tab = QTabWidget(self)
        #
        for key, widget in self.tabs.items():
            self.widget_tab.addTab(widget, key)
        # self.widget_tab.tabBar().hide()

        self.hbox.addWidget(self.widget_tab)

    def slots(self):
        self.widget_tab.currentChanged.connect(self.on_tab_current_changed)
        self.widget_tab.setCurrentIndex(self.context.page_index)
        self.context.q_object.change_tab.connect(self.on_change_tab)
        for tab in self.tabs.values():
            self.page_changed.connect(tab.on_page_change)

        # 连接消息处理
        self.connect_message()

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
            self.page_changed.emit(self.widget_tab.widget(index))
            self.context.page_index = index
            self.connect_message()
        else:
            self.widget_tab.setCurrentIndex(self.context.page_index)

        for i in range(self.widget_tab.count()):
            tab = self.widget_tab.widget(i)
            if tab.name == "抓包设置":
                continue
            tab.reset_data()
            pass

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
        self.context.message.post_message.connect(self.widget_tab.currentWidget().on_post_message)

    def on_change_tab(self, name):
        tab = self.tabs.get(name)
        if tab:
            self.widget_tab.setCurrentWidget(tab)

    def get_show_info(self):
        widget = self.widget_tab.currentWidget()
        return widget.console.get_text()
