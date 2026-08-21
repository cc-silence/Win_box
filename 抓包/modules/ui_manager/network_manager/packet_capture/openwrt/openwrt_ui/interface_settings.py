import os
import traceback

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMovie, QIcon
from PySide6.QtWidgets import QWidget, QSplitter, QFileDialog

from message import Message
from mlib import get_app
from mlib.app_refresh import AppRefresh
from mlib.ssh_utils import SSHClientWarp
from mlib.web_tool import WebTool
from modules.ui_manager.network_manager.packet_capture.joblib import PCControlCodes, ReportType, ErrorTranslate, Job, \
    JobPool
from modules.ui_manager.network_manager.packet_capture.openwrt.core.pmkid import OpenwrtPmkidEnvCheck
from modules.ui_manager.network_manager.packet_capture.openwrt.core.depend import OpenwrtWebCheckJob, OpenwrtDependDownloadJob, OpenwrtDependInstallJob
try:
    from modules.ui_manager.network_manager.packet_capture.ubuntu.core.core_ubuntu import UbuntuWebCheckJob
except ImportError:
    UbuntuWebCheckJob = None
from modules.ui_manager.network_manager.packet_capture.openwrt.core.reaver import OpenwrtReaverEnvCheck
from modules.ui_manager.network_manager.packet_capture.openwrt.core.tcpdump import OpenwrtTcpdumpEnvCheck
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage
from modules.ui_manager.network_manager.packet_capture.openwrt.public.nfs_ctl import NFSEnvCheck, OPENWRT_NFS_KMOD
from modules.ui_manager.network_manager.packet_capture.openwrt.public.ssh import SSHLogin


class SSHConnectJob(Job):
    name = "SSHConnectJob"
    ssh_status_changed = Signal(bool)
    context: OPCContext

    def __init__(self, context: OPCContext, parent=None):
        super(SSHConnectJob, self).__init__(context, parent=parent)

    @property
    def ssh_client(self) -> SSHClientWarp:
        return self.context.ssh_warp

    def job(self):

        if self.ssh_client.active:
            self.ssh_status_changed.emit(True)
            return
        # 正在连接
        error = None
        self.ssh_status_changed.emit(True)
        try:
            # breakpoint()
            SSHLogin(self.context)()
        except Exception as e:
            print(traceback.format_exc())
            error = e
        if self.ssh_client and self.ssh_client.active:
            self.context.success("路由器登录成功。")
        else:
            self.ssh_status_changed.emit(self.ssh_client.active)
            if self.status == self.JobStatus.Running:
                self.context.error("路由器登录失败，"
                                   "可能是因为路由器没有连接，或者ssh设置填写有误，"
                                   "请自行检查后重试")
                if error:
                    self.context.error(f"SSH Error: {str(error)}")
                    self.context.report(ReportType.Error, str(error))


class OpenwrtPmkidDownloadPool(JobPool):
    def __init__(self, context, parent=None):
        super(OpenwrtPmkidDownloadPool, self).__init__(context, 1, parent)
        self.job1 = OpenwrtWebCheckJob(context)
        self.jobs.append(self.job1)

        self.job2 = None
        if UbuntuWebCheckJob is not None:
            self.job2 = UbuntuWebCheckJob(context)
            self.jobs.append(self.job2)

        self.job3 = OpenwrtDependDownloadJob(context)
        self.jobs.append(self.job3)

        self.job3.finished.connect(lambda: WebTool.remove_apt_conf())


class OpenwrtPmkidInstallPoll(JobPool):
    def __init__(self, context, parent=None):
        super(OpenwrtPmkidInstallPoll, self).__init__(context, 1, parent)
        self.job1 = OpenwrtDependInstallJob(context)
        self.jobs.append(self.job1)


from QtUI.opwrt_packet_capture.openwrt_pmkid_settings_ui import Ui_OpenwrtPmkidSettings


class OpenwrtPmkidSettings(QWidget, AppRefresh, Ui_OpenwrtPmkidSettings):
    name = "抓包设置"

    def __init__(self, context: OPCContext, parent=None):
        super(OpenwrtPmkidSettings, self).__init__(parent)
        self.setupUi(self)

        self.context = context

        self.download_pool = OpenwrtPmkidDownloadPool(self.context)
        self.install_pool = OpenwrtPmkidInstallPoll(self.context)

        self.loading_gif = ":/icons/images/icons/loading.gif"
        self.loading_movie = QMovie(self.loading_gif)
        self.movie_btns = []

        self.setup_ui()
        self.slots()
        self.init()

    def closeEvent(self, event) -> None:
        self.ssh_logout()
        super().closeEvent(event)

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
        elif msg_type == PCMessage.Running:  # 开始一个作业
            pass
        elif msg_type == PCMessage.Stop:  # 所有作业停止
            pass
        elif msg_type == PCMessage.JobStart:  # 作业开始
            pass
        elif msg_type == PCMessage.JobStop:  # 作业停止
            pass
        elif msg_type == PCMessage.PoolStart:  # 开始一个作业池
            pool = msg
            if pool == self.download_pool:
                self.movie_btns.append(self.start_download_btn)
                self.loading_movie.start()
            elif pool == self.install_pool:
                self.movie_btns.append(self.start_install_btn)
                self.loading_movie.start()
            self.console.clear()
            self.console.move_to_end()
        elif msg_type == PCMessage.PoolStop:  # 作业池结束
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

    def setup_ui(self):

        self.splitter = QSplitter(self)
        self.splitter.setOrientation(Qt.Horizontal)

        self.install_package_path.setLabelText("安装包储存路径：")
        self.save_path.setLabelText("抓包储存路径：")

        self.splitter.addWidget(self.container)
        self.splitter.addWidget(self.console)
        self.grid_layout.addWidget(self.splitter)

    def init(self):
        app = get_app()
        cfg = self.context.config
        gsc = app.config_manager.get_config('global')

        # 初始化ssh设置
        try:
            port = eval(self.context.ssh_port)
        except Exception:
            port = 22
            self.context.ssh_port = '22'

        self.ssh_setting_group.ssh_host.setText(self.context.ssh_host)
        self.ssh_setting_group.ssh_port.setValue(port)
        self.ssh_setting_group.ssh_user.setText(self.context.ssh_user)
        self.ssh_setting_group.ssh_password.setText(self.context.ssh_password)

        # 初始化功能

        self.pmkid_checkbox.setChecked(self.context.functions.pmkid)
        self.tcpdump_checkbox.setChecked(self.context.functions.tcpdump)
        self.reaver_checkbox.setChecked(self.context.functions.reaver)
        self.nfs_checkbox.setChecked(self.context.functions.nfs)

        # 初始化抓包保存目录
        self.save_path.set_text(self.context.save_dir)

        # 初始化扫描时间
        self.signal_scan_time.setValue(self.context.scan_time)

        # 初始化界面刷新间隔
        self.interface_update_interval.setValue(self.context.interval)
        # 初始化工作频段 暂不支持5G抓包，所以强制禁用5G选项
        # self.frequency_band_2_4G.setChecked(True)
        # self.frequency_band_2_4G.setEnabled(True)
        # self.frequency_band_2_4G.setChecked(False)
        # self.frequency_band_5_0G.setEnabled(False)

        # if self.context.worker_band == '2.4G':
        #     self.frequency_band_2_4G.setChecked(True)
        # else:
        #     self.frequency_band_5_0G.setChecked(True)

        # 初始化自动打开目录
        self.auto_open_dir.setChecked(cfg.get_prop('pmkid.openwrt.auto_open_dir'))

        # Pmkid安装
        # 安装包路径
        self.install_package_path.set_text(self.context.install_package_dir)

        # 代理IP和端口
        self.proxy_ip.setText(gsc.get_prop('proxy.ip'))
        self.proxy_port.setValue(gsc.get_prop('proxy.port'))
        self.password_path.setText(self.context.crack_password_password_dir)
        self.password_num.setText(f"密码数量：{self.calculate_password_num(self.password_path.text())}")

    def calculate_password_num(self, password_path):
        password_num = 0
        if not os.path.isfile(password_path):
            return "文件不存在"
        with open(password_path, "r") as fr:
            while fr.readline():
                password_num += 1
        self.context.config.set_prop("pmkid.openwrt.crack_password.password_num", password_num)
        return password_num

    def slots(self):
        app = get_app()
        gsc = app.config_manager.get_config('global')
        cfg = self.context.config
        self.proxy_ip.editingFinished.connect(lambda: gsc.set_prop('proxy.ip', self.proxy_ip.text()))
        self.proxy_port.editingFinished.connect(lambda: gsc.set_prop('proxy.port', self.proxy_port.value()))
        cfg.value_changed.connect(self.on_config_change)
        # ssh
        self.context.q_object.ssh_changed.connect(self.ssh_change)
        self.ssh_change(self.context.ssh_warp)

        ssh_seeting = self.ssh_setting_group

        ssh_seeting.ssh_host.editingFinished.connect(
            lambda: self.context.config.set_prop(
                'pmkid.openwrt.ssh.host',
                self.ssh_setting_group.ssh_host.text())
        )

        ssh_seeting.ssh_port.valueChanged.connect(
            lambda: self.context.config.set_prop(
                'pmkid.openwrt.ssh.port',
                self.ssh_setting_group.ssh_port.text())
        )

        ssh_seeting.ssh_user.editingFinished.connect(
            lambda: self.context.config.set_prop(
                'pmkid.openwrt.ssh.user',
                self.ssh_setting_group.ssh_user.text()
            )
        )

        ssh_seeting.ssh_password.editingFinished.connect(
            lambda: self.context.config.set_prop(
                'pmkid.openwrt.ssh.password',
                self.ssh_setting_group.ssh_password.text()
            )
        )

        #TODO： 猜密码的密码路径,下面这部分在界面打开后修改猜密码字典路径的时候没有生效，只是在开始生效了一次
        self.password_path.editingFinished.connect(
            lambda : self.context.config.set_prop(
                'pmkid.openwrt.crack_password.password_dir',
                self.password_path.text()
            )
        )
        ssh_seeting.ssh_login_button.clicked.connect(self.on_ssh_login_button_clicked)

        # 功能項
        def set_pmkid_checkbox(state):
            self.context.functions.pmkid = bool(state == Qt.Checked)
            self.pmkid_version.setEnabled(self.context.functions.pmkid)

        self.pmkid_checkbox.stateChanged.connect(set_pmkid_checkbox)

        def set_tcpdump_checkbox(state):
            self.context.functions.tcpdump = bool(state == Qt.Checked)
            self.tcpdump_version.setEnabled(self.context.functions.tcpdump)

        self.tcpdump_checkbox.stateChanged.connect(set_tcpdump_checkbox)

        def set_reaver_checkbox(state):
            self.context.functions.reaver = bool(state == Qt.Checked)
            self.reaver_version.setEnabled(self.context.functions.reaver)

        self.reaver_checkbox.stateChanged.connect(set_reaver_checkbox)

        def set_nfs_checkbox(state):
            self.context.functions.nfs = bool(state == Qt.Checked)
            self.nfs_version.setEnabled(self.context.functions.nfs)

        self.nfs_checkbox.stateChanged.connect(set_nfs_checkbox)

        # other
        self.install_package_path.textChanged.connect(self.install_package_dir_changed)
        self.start_download_btn.clicked.connect(self.on_start_download)
        self.stop_download_btn.clicked.connect(self.on_stop_download)
        self.start_install_btn.clicked.connect(self.on_start_install)
        self.stop_install_btn.clicked.connect(self.on_stop_install)

        self.save_path.textChanged.connect(self.on_save_path_changed)
        self.signal_scan_time.valueChanged.connect(self.on_signal_scan_time_changed)
        self.interface_update_interval.valueChanged.connect(self.on_interface_update_interval_changed)

        self.install_pool.finished.connect(self.update_version)

        self.auto_open_dir.stateChanged.connect(lambda state:
                                                self.context.config.set_prop(
                                                    'pmkid.openwrt.auto_open_dir',
                                                    bool(state == Qt.Checked))
                                                )
        self.select_password.clicked.connect(self.open_password_path)
        self.loading_movie.frameChanged.connect(self.on_movie_frame_changed)

        gsc.value_changed.connect(self._on_global_config_changed)

    def open_password_path(self):
        # 选择跑包字典的槽函数
        file, _ = QFileDialog.getOpenFileName(self, caption="选择密码文件", filter="ALL Files(*)")
        self.password_path.setText(file)
        self.context.config.set_prop("pmkid.openwrt.crack_password.password_dir", self.password_path.text())
        self.password_num.setText(f"密码数量：{self.calculate_password_num(file)}")

    def on_save_path_changed(self, save_path: str):
        self.context.save_dir = save_path
        print(self.context.save_dir)

    def on_signal_scan_time_changed(self, t: int):
        self.context.scan_time = t

    def on_interface_update_interval_changed(self, interval: int):
        self.context.interval = interval

    def update_version(self):
        # 如果没有登录则尝试登录ssh
        if not self.context.ssh_warp or not self.context.ssh_warp.active:
            self.on_ssh_login_button_clicked()
        if self.context.ssh_warp and self.context.ssh_warp.active:
            pmkid_text = '未安装'
            if self.context.os_main_ver <= 18:
                pmkid_text = '不支持'
                self.context.depends.pmkid = False
                self.context.functions.pmkid = False
                self.pmkid_checkbox.setChecked(False)
                self.pmkid_checkbox.setDisabled(True)
                self.context.warning("你的路由器不支持PMKID抓包！\n"
                                     "已自动禁用PMKID抓包功能\n"
                                     f"原因是你的路由器系统版本是：{self.context.os_main_ver}版本不支持PMKID")
            else:
                pmkid_depend = OpenwrtPmkidEnvCheck.get_dependent(self.context)
                if pmkid_depend:
                    self.context.warning(
                        "目前無法使用Pmkid抓包功能,原因是下列依賴尚未安裝：\n{}\n请尝试使用的下载和安装功能进行下载并安装！".format(
                            pmkid_depend))
                else:
                    pmkid_text = '已安裝'
                self.context.depends.pmkid = bool(not pmkid_depend)
            self.pmkid_version.setText(pmkid_text)

            tcpdump_text = '未安装'
            tcpdump_depend = OpenwrtTcpdumpEnvCheck.get_dependent(self.context)
            if tcpdump_depend:
                self.context.warning(
                    "目前無法使用常規抓包功能,原因是下列依賴尚未安裝：\n{}\n请尝试使用的下载和安装功能进行下载并安装！".format(
                        tcpdump_depend))
            else:
                tcpdump_text = '已安裝'
            self.tcpdump_version.setText(tcpdump_text)
            self.context.depends.tcpdump = bool(not tcpdump_depend)

            reaver_text = '未安装'
            reaver_depend = OpenwrtReaverEnvCheck.get_dependent(self.context)
            if reaver_depend:
                self.context.warning(
                    "目前無法使用秒Pin抓包功能,原因是下列依賴尚未安裝：\n{}\n请尝试使用的下载和安装功能进行下载并安装！".format(
                        reaver_depend))
            else:
                reaver_text = '已安裝'
            self.reaver_version.setText(reaver_text)
            self.context.depends.reaver = bool(not reaver_depend)

            nfs_text = '未安装'
            if not self.context.supports.nfs:
                nfs_text = '不支持'
                self.context.depends.nfs = False
                self.context.functions.nfs = False
                self.nfs_checkbox.setChecked(False)
                self.nfs_checkbox.setDisabled(True)
                self.context.warning("你的路由器不支持NFS文件共享！\n"
                                     "已自动禁用NFS文件共享功能\n"
                                     f"原因是你的路由器没有集成：{OPENWRT_NFS_KMOD}模块")
            else:
                nfs_depend = NFSEnvCheck.get_dependent(self.context)
                self.context.depends.nfs = bool(not nfs_depend)
                if nfs_depend:
                    if self.context.functions.nfs:
                        self.context.warning(
                            "目前無法使用NFS功能,原因是下列依賴尚未安裝：\n{}\n请尝试使用的下载和安装功能进行下载并安装！".format(
                                nfs_depend))
                else:
                    nfs_text = '已安裝'
            self.nfs_version.setText(nfs_text)

    def install_package_dir_changed(self, package_dir):
        self.context.install_package_dir = package_dir

    def on_start_download(self):
        if self.context.status == self.context.PCStatus.Stop:
            self.download_pool.start()
        # pass

    def on_stop_download(self):
        self.download_pool.stop()
        self.download_pool.wait()

    def on_start_install(self):
        if self.context.status == self.context.PCStatus.Stop:
            self.install_pool.start()

    def on_stop_install(self):
        self.install_pool.stop()
        self.install_pool.wait()

    def on_ssh_login_button_clicked(self):
        """
        ssh登录路由器
        :return:
        """
        if self.context.ssh_warp.active:
            self.ssh_logout()
        else:
            self.ssh_login()

    def ssh_login(self):
        def ssh_connected():
            self.ssh_setting_group.ssh_login_button.setEnabled(True)
            if not self.context.ssh_warp.active:
                return
            self.update_version()
            frequency_band = self.context.support_frequency_band
            if frequency_band:
                # if frequency_band < 2:  # 暂不支持5G抓包，所以强制禁用5G选项
                #     self.frequency_band_5_0G.setEnabled(False)
                #     self.frequency_band_2_4G.setChecked(True)
                # else:
                #     self.frequency_band_2_4G.setEnabled(True)
                #     self.frequency_band_5_0G.setEnabled(True)
                if frequency_band == 1:
                    self.frequency_band_text.setText("单频")
                if frequency_band == 2:
                    self.frequency_band_text.setText("双频")
                if frequency_band == 3:
                    self.frequency_band_text.setText("三频")
            else:
                self.frequency_band_text.setText("未知")
            os_ver = self.context.os_ver if self.context.os_ver else "未知"
            self.os_ver.setText(os_ver)

        self.ssh_setting_group.ssh_login_button.setDisabled(True)
        self.ssh_change(self.context.ssh_warp)
        self._ssh_connect_job = SSHConnectJob(self.context)
        self._ssh_connect_job.finished.connect(ssh_connected)
        self._ssh_connect_job.start()

    def ssh_logout(self):
        self.context.ssh_warp.close()

    def ssh_change(self, ssh: SSHClientWarp):
        """
        SSH连接或断开时的槽函数
        :return:
        """
        if ssh.active:
            self.ssh_setting_group.ssh_login_button.setText("登出")
            self.group_install.setEnabled(True)
            self.group_packet_capture.setEnabled(True)
            self.crack_password.setEnabled(True)
        else:
            self.ssh_setting_group.ssh_login_button.setText("登录")
            self.group_install.setEnabled(False)
            self.group_packet_capture.setEnabled(False)
            self.crack_password.setEnabled(False)

    def on_movie_frame_changed(self):
        """
        界面动画帧改变
        :return:
        """
        for btn in self.movie_btns:
            btn.setIcon(self.loading_movie.currentPixmap())
        self.refresh()

    def on_config_change(self, key, value):
        if key == 'pmkid.openwrt.scan_time':
            self.signal_scan_time.blockSignals(True)
            self.signal_scan_time.setValue(value)
            self.signal_scan_time.blockSignals(False)

    def on_page_change(self, page):
        pass

    def _on_global_config_changed(self, attr, value):
        if attr == 'proxy.ip':
            self.proxy_ip.blockSignals(True)
            self.proxy_ip.setText(value)
            self.proxy_ip.blockSignals(False)
        elif attr == 'proxy.port':
            self.proxy_port.blockSignals(True)
            self.proxy_port.setValue(value)
            self.proxy_port.blockSignals(False)
