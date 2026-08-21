import os
import select
import subprocess

import paramiko
from PySide6.QtCore import QObject, Signal

from mlib.file_tool import StringUtils
from mlib.shell_exec import ShellExec

from mlib.ssh_utils import SSHClientWarp, SSHMonitor, ssh_connect, LE
from modules.ui_manager.network_manager.packet_capture.joblib import PCContext
from modules.ui_manager.network_manager.packet_capture.pkg_utils import OpkgPackageManager
from modules.ui_manager.network_manager.packet_capture.public.base import LOG
from modules.ui_manager.network_manager.packet_capture.public.work_dir import WorkDirFactory
from utils import Utils


class AutoFinish:
    """
    自动完成时间
    """
    prev_time = 0
    finish_time = 0
    prev_table = 0


class OPCContextQObject(QObject):
    change_tab = Signal(str)
    ssh_changed = Signal(SSHClientWarp)


class _ConfigProps:
    def __init__(self, config, path):
        self._config = config
        self._path = path

    def __setitem__(self, key, value):
        self._config.set_prop(f'{self._path}.{key}',value)

    def __getitem__(self, item):
        return self._config.get_prop(self._path)[item]


class _Functions(_ConfigProps):
    """
    是否启用了特定功能
    """
    def __init__(self, config):
        super().__init__(config, 'pmkid.openwrt.functions')

    @property
    def pmkid(self):
        return self['pmkid']

    @pmkid.setter
    def pmkid(self, value):
        self['pmkid'] = value

    @property
    def tcpdump(self):
        return self['tcpdump']

    @tcpdump.setter
    def tcpdump(self, value):
        self['tcpdump'] = value

    @property
    def reaver(self):
        return self['reaver']

    @reaver.setter
    def reaver(self, value):
        self['reaver'] = value

    @property
    def nfs(self):
        return self['nfs']

    @nfs.setter
    def nfs(self, value):
        self['nfs'] = value


class _Depends(_ConfigProps):
    """
    是否安装了特定依赖
    """
    def __init__(self, config):
        super().__init__(config, 'pmkid.openwrt.depends')

    @property
    def pmkid(self):
        return self['pmkid']

    @pmkid.setter
    def pmkid(self, value):
        self['pmkid'] = value

    @property
    def tcpdump(self):
        return self['tcpdump']

    @tcpdump.setter
    def tcpdump(self, value):
        self['tcpdump'] = value

    @property
    def reaver(self):
        return self['reaver']

    @reaver.setter
    def reaver(self, value):
        self['reaver'] = value

    @property
    def nfs(self):
        return self['nfs']

    @nfs.setter
    def nfs(self, value):
        self['nfs'] = value


class _Supports(_ConfigProps):
    def __init__(self, config):
        super().__init__(config, 'pmkid.openwrt.supports')

    @property
    def nfs(self):
        return self['nfs']

    @nfs.setter
    def nfs(self, value):
        self['nfs'] = value


class _Efficients(_ConfigProps):
    def __init__(self, config):
        super().__init__(config, 'pmkid.openwrt.efficients')

    @property
    def nfs(self):
        return self['nfs']

    @nfs.setter
    def nfs(self, value):
        self['nfs'] = value


class OPCContext(PCContext):
    def __init__(self, config):
        super().__init__(config)
        self._ssh_client: paramiko.SSHClient = None
        self._ssh_warp: SSHClientWarp = SSHClientWarp()
        self._ssh_monitor = SSHMonitor()
        self.q_object = OPCContextQObject()
        self._ssh_monitor.closed.connect(lambda: self.q_object.ssh_changed.emit(self.ssh_warp))
        self._os_ver = ''  # 当前系统版本
        self._driver = ''  # 当前天线设备
        self._macaddr = ''  # 当前无线网卡mac地址
        self._channel = '1-13'  # 工作信道
        self._functions = _Functions(self.config)
        self._depends = _Depends(self.config)
        self._supports = _Supports(self.config)
        self._efficients = _Efficients(self.config)
        self.ssh_changed = self.q_object.ssh_changed

    @property
    def os_ver(self):
        return self._os_ver

    @os_ver.setter
    def os_ver(self, value):
        self._os_ver = value

    @property
    def os_main_ver(self):
        splits = self._os_ver.split('.')
        try:
            return int(splits[0]) if splits else 0
        except ValueError as e:
            LOG.error(str(e))
            return 0

    @property
    def macaddr(self):
        return self._macaddr

    @macaddr.setter
    def macaddr(self, value):
        self._macaddr = value

    @property
    def driver(self):
        return self._driver

    @driver.setter
    def driver(self, value):
        self._driver = value

    @property
    def channel(self):
        return self._channel

    @channel.setter
    def channel(self, value):
        self._channel = value

    @property
    def fs_type(self):
        if self.supports.nfs and self.efficients.nfs and self.functions.nfs:
            _fs_type = WorkDirFactory.NFS
        else:
            _fs_type = WorkDirFactory.SSH
        return _fs_type

    @property
    def functions(self) -> _Functions:
        return self._functions

    @property
    def depends(self) -> _Depends:
        return self._depends

    @property
    def supports(self):
        return self._supports

    @property
    def efficients(self):
        return self._efficients

    def exec_cmd(self, cmd, *, show_result=False, show_cmd=False, rm_lf=False, get_pty=True):
        """

        :param cmd:
        :param show_result: 是否在软件console中输出返回信息
        :param show_cmd: 命令执行前是否显示到软件console中
        :param rm_lf: 是否删除返回结果的末尾换行符
        :param get_pty: 是否使用伪终端
        :return: 命令执行的打印信息
        """
        self: OPCContext
        ssh = self.ssh_warp
        if isinstance(cmd, (tuple, list)):
            cmd = ssh.build_cmd(cmd)
        if show_cmd:
            self.text(cmd)

        if ssh.active:
            result = ssh.exec(cmd, get_pty=get_pty)
        else:
            result = "连接已断开"
        if isinstance(result, str):
            self.text(f'{result}')
        else:
            stdout = result[1]
            channel = stdout.buffer.channel  # 通道
            channel: paramiko.Channel
            results = []

            cache = []
            while not channel.exit_status_ready():
                read_list, _, _ = select.select([channel.fileno()], [], [])
                if not read_list:
                    continue
                text, data = ssh._read_ssh_buffer(channel)
                text, data = ssh._dispose_cache(cache, text, data, results)

                if text and show_result:
                    cache.clear()
                    self.text(text)

            text, data = ssh._read_ssh_buffer(channel)
            text, data = ssh._dispose_cache(cache, text, data, results)
            if text and show_result:
                cache.clear()
                self.text(text)
            result = StringUtils.decoded(b''.join(results))
            if result is None:
                result = str(b''.join(results))
        return result.rstrip(LE) if rm_lf else result

    def create_work_dir(self):
        self._mk_work_dir()
        # if not os.path.exists(self.local_work_dir):
        #     os.makedirs(self.local_work_dir, exist_ok=True)
        # if self.ssh_warp.active:
        #     if not self.ssh_warp.path.exists(self.remote_work_dir):
        #         self.ssh_warp.path.makedirs(self.remote_work_dir, exist_ok=True)
        self.clean_temp()

    def _mk_work_dir(self):
        """
        创建抓包临时工作目录
        :param work_dir:
        :return:
        """
        # 创建抓包临时工作目录
        factory = WorkDirFactory()
        self.work_dir = factory.create(self.local_work_dir,
                                       self.remote_work_dir,
                                       self.ssh_warp,
                                       self.fs_type,
                                       use_subdir=True)

    def clean_temp(self):
        self.work_dir.destroy_files()

    @property
    def ssh_client(self):
        return self._ssh_client

    @property
    def ssh_warp(self):
        return self._ssh_warp

    @property
    def ssh_monitor(self):
        return self._ssh_monitor

    @property
    def interface(self):
        """网卡设备"""
        return self.config.get_prop('pmkid.openwrt.interface')

    @interface.setter
    def interface(self, value):
        self.config.set_prop('pmkid.openwrt.interface', value)

    @property
    def scan_time(self):
        """扫描时间"""
        return self.config.get_prop('pmkid.openwrt.scan_time')

    @scan_time.setter
    def scan_time(self, value):
        self.config.set_prop('pmkid.openwrt.scan_time', value)

    @property
    def local_work_dir(self):
        return self.config.get_prop('pmkid.openwrt.local_work_dir')

    @local_work_dir.setter
    def local_work_dir(self, value):
        self.config.set_prop('pmkid.openwrt.local_work_dir', value)

    @property
    def remote_work_dir(self):
        return self.config.get_prop('pmkid.openwrt.remote_work_dir')

    @remote_work_dir.setter
    def remote_work_dir(self, value):
        self.config.set_prop('pmkid.openwrt.remote_work_dir', value)

    @property
    def save_dir(self):
        return self.config.get_prop('pmkid.openwrt.save_dir')

    @save_dir.setter
    def save_dir(self, value):
        self.config.set_prop('pmkid.openwrt.save_dir', value)

    # 猜密码数量，这个属性比较特殊，储存主要是为了传递好传递，初始化的时候不会读取，而是直接计算
    @property
    def crack_password_num(self):
        return self.config.get_prop("pmkid.openwrt.crack_password.password_num")

    @crack_password_num.setter
    def crack_password_num(self, value):
        self.config.set_prop("pmkid.openwrt.crack_password.password_num", value)

    @property
    def crack_password_password_dir(self):
        return self.config.get_prop('pmkid.openwrt.crack_password.password_dir')

    @crack_password_password_dir.setter
    def crack_password_password_dir(self, value):
        self.config.set_prop('pmkid.openwrt.crack_password.password_dir', value)

    @property
    def interval(self):
        """界面刷新间隔时间"""
        return self.config.get_prop('pmkid.openwrt.interval')

    @interval.setter
    def interval(self, value):
        self.config.set_prop('pmkid.openwrt.interval', value)

    @property
    def worker_band(self):
        return self.config.get_prop('pmkid.openwrt.worker_band')

    @worker_band.setter
    def worker_band(self, value):
        value = value.upper()
        if value in ['2.4G', '5.0G']:
            self.config.set_prop('pmkid.openwrt.worker_band', value)
        else:
            raise ValueError(f"worker_band value range in {value} not {value}")

    @property
    def support_bands(self):
        if self.support_frequency_band == 1:
            return ['2.4G']
        elif self.support_frequency_band == 2:
            return ['2.4G', '5.0G']
        return ['2.4G']

    @property
    def support_frequency_band(self):
        return self.config.get_prop('pmkid.openwrt.support_frequency_band')

    @support_frequency_band.setter
    def support_frequency_band(self, value):
        self.config.set_prop('pmkid.openwrt.support_frequency_band', value)

    def get_working_band(self):
        """
        工作频段
        :return:
        """
        working_band = '2'  # 工作频段
        if self.worker_band == '2.4G':
            working_band = '2'
        else:
            working_band = '5'
        return working_band

    @property
    def auto_finish(self):
        """自动结束时间"""
        return self.config.get_prop('pmkid.openwrt.auto_finish')

    @auto_finish.setter
    def auto_finish(self, value):
        self.config.set_prop('pmkid.openwrt.auto_finish', value)

    @property
    def pin_auto_finish(self):
        return self.config.get_prop('pmkid.openwrt.pin_auto_finish')

    @pin_auto_finish.setter
    def pin_auto_finish(self, value):
        self.config.set_prop('pmkid.openwrt.pin_auto_finish', value)

    @property
    def auto_open_dir(self):
        """自动结束时间"""
        return self.config.get_prop('pmkid.openwrt.auto_open_dir')

    @auto_open_dir.setter
    def auto_open_dir(self, value):
        self.config.set_prop('pmkid.openwrt.auto_open_dir', value)

    @property
    def page_index(self):
        """当前视图索引"""
        return self.config.get_prop('pmkid.openwrt.page_index')

    @page_index.setter
    def page_index(self, value):
        """当前视图索引"""
        self.config.set_prop('pmkid.openwrt.page_index', value)

    @property
    def install_package_dir(self):
        return self.config.get_prop('pmkid.openwrt.install_package_dir')

    @install_package_dir.setter
    def install_package_dir(self, value):
        self.config.set_prop('pmkid.openwrt.install_package_dir', value)

    @property
    def ssh_config(self):
        return self.config.get_prop('pmkid.openwrt.ssh')

    @property
    def ssh_host(self):
        return self.config.get_prop('pmkid.openwrt.ssh.host')

    @ssh_host.setter
    def ssh_host(self, host):
        self.config.set_prop('pmkid.openwrt.ssh.host', host)

    @property
    def ssh_port(self):
        return self.config.get_prop('pmkid.openwrt.ssh.port')

    @ssh_port.setter
    def ssh_port(self, port):
        self.config.set_prop('pmkid.openwrt.ssh.port', str(port))

    @property
    def ssh_user(self):
        return self.config.get_prop('pmkid.openwrt.ssh.user')

    @ssh_user.setter
    def ssh_user(self, user):
        self.config.set_prop('pmkid.openwrt.ssh.user', user)

    @property
    def ssh_password(self):
        return self.config.get_prop('pmkid.openwrt.ssh.password')

    @ssh_password.setter
    def ssh_password(self, password):
        self.config.set_prop('pmkid.openwrt.ssh.password', password)

    @property
    def memory_limit(self):
        return int(self.config.get_prop('pmkid.openwrt.memory_limit'))

    @memory_limit.setter
    def memory_limit(self, memory_limit):
        self.config.set_prop('pmkid.openwrt.memory_limit', int(memory_limit))
