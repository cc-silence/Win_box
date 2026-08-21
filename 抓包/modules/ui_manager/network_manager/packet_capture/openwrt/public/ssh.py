import paramiko

from mlib.ssh_utils import ssh_connect
from modules.ui_manager.network_manager.packet_capture.pkg_utils import OpkgPackageManager
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.openwrt.public.nfs_ctl import OPENWRT_NFS_KMOD
from modules.ui_manager.network_manager.packet_capture.public.ufw_utils import UfwUtils, UfwRuleMode


class SSHLogin:
    def __init__(self,context):
        self._context: OPCContext = context

    def __call__(self, hostname=None, port=None, username=None, password=None):
        """
        SSH登录
        :param hostname:
        :param port:
        :param username:
        :param password:
        :return:
        """
        from modules.ui_manager.network_manager.packet_capture.openwrt.public.openwrt_utils import OpenwrtUtils
        self._context.info("正在登录路由器，请稍候...")

        self._context.q_object.ssh_changed.emit(self._context.ssh_warp)
        if hostname is None and port is None:
            ssh = self._context.config.get_prop('pmkid.openwrt.ssh')
            hostname = ssh['host']
            port = ssh['port']
            username = ssh['user']
            password = ssh['password']
            # password = shlex.quote(password)

        # 放行SSH端口
        self._context.info(f"正在放行SSH登录端口")
        UfwUtils.add_rule(UfwRuleMode.Allow, port, comment='ssh')
        self._context.success(f"SSH端口登录放行完成")


        ssh_client = paramiko.SSHClient()
        ssh_client = ssh_connect(ssh_client, hostname, port, username=username, password=password)
        self._context._ssh_client = ssh_client
        self._context._ssh_warp.change_client(self._context.ssh_client)
        self._context.q_object.ssh_changed.emit(self._context.ssh_warp)
        if self._context.ssh_warp.active:
            self._context._ssh_monitor.start(self._context.ssh_warp.ssh_client.get_transport())
            # 获取支持的频段数
            frequency_band = OpenwrtUtils.get_frequency_band(self._context)
            if frequency_band.isdecimal():
                frequency_band = int(frequency_band)
                self._context.support_frequency_band = frequency_band
            else:
                self._context.support_frequency_band = 0
            # 获取系统版本号
            self._context.os_ver = self.get_os_ver()

            # 检测是否支持NFS
            opkg = OpkgPackageManager(self._context.ssh_warp)
            self._context.supports.nfs = opkg.is_installed(OPENWRT_NFS_KMOD)

        return self._context._ssh_client

    def get_os_ver(self):
        os_ver = self._context.exec_cmd(
            r"""echo $(awk -F= '/DISTRIB_RELEASE/{print $2}' /etc/openwrt_release | cut -d "'" -f 2)""",
            rm_lf=True)
        splits = os_ver.split('.')
        # 没有获取到版本号的情况下使用git版本号代替
        if len(splits) == 0 or not splits[0].isdigit():
            os_ver = self._context.exec_cmd(
                r"""awk '/Version.*/{print $2}' /usr/lib/opkg/info/luci.control | cut -d "-" -f 2""",
                rm_lf=True)
        return os_ver
