import re

from message import Message
from mlib.atc_api import AtcApi
from mlib.shell_exec import ShellExec
from mlib.ssh_utils import SSHClientWarp
from modules.ui_manager.network_manager.packet_capture.joblib import ReportType
from modules.ui_manager.network_manager.packet_capture.pkg_utils import PackageManagerFactory
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_check_base import EnvCheckBase
from modules.ui_manager.network_manager.packet_capture.openwrt.public.openwrt_utils import OpenwrtUtils
from utils import Utils


class NFSEnvCheck(EnvCheckBase):
    name = "NFS"
    apt_packages = ['nfs-kernel-server']
    opkg_packages = ['kmod-fs-nfs', 'kmod-fs-nfs-common', 'kmod-fs-nfs-v3', 'nfs-utils']

    @classmethod
    def use(cls, context: OPCContext):
        return context.functions.nfs

    @classmethod
    def get_apt_dependent(cls, context: OPCContext):
        result = []
        factory = PackageManagerFactory()
        apt = factory.create('apt')
        # breakpoint()
        if not apt.is_installed('nfs-kernel-server'):
            result.append('nfs-kernel-server')
        return result

    @classmethod
    def get_opkg_dependent(cls, context: OPCContext):
        result = []
        factory = PackageManagerFactory()
        opkg = factory.create('opkg', context.ssh_warp)

        # if not opkg.is_installed('kmod-fs-nfs'):
        #     result.append('kmod-fs-nfs')
        # if not opkg.is_installed('kmod-fs-nfs-common'):
        #     result.append('kmod-fs-nfs-common')
        # if not opkg.is_installed('kmod-fs-nfs-v3') and not opkg.is_installed('kmod-fs-nfs-v4'):
        #     result.append('kmod-fs-nfs-v3')
        if (opkg.is_installed('kmod-fs-nfs') |
                opkg.is_installed('kmod-fs-nfs-v3') |
                opkg.is_installed('kmod-fs-nfs-v4')):
            if not opkg.is_installed('nfs-utils'):
                result.append('nfs-utils')

        return result

    @classmethod
    def check_opkg_support(cls, context: OPCContext, packages):
        """
        检查opkg软件源中是否存在需要下载的包
        :param packages:
        :return:
        """
        if len(packages) > 1:
            available = OpenwrtUtils.get_disk_space(context)['available']
            if available < 500:
                context.report(ReportType.Warning, "路由器空间小于500kb,可能无法安装NFS，\n"
                                                   "请考虑手动清理空间，\n"
                                                   "或者在设置界面禁用NFS功能！")
        undiscovered_packages = set(cls.opkg_packages).intersection(packages)
        if undiscovered_packages:
            context.warning(
                "你的路由器中未找到{}的如下软件包的下载地址：{}".format(
                    cls.name,
                    (',\n'.join(undiscovered_packages))
                )
            )
            context.report(ReportType.Warning, f"下载依赖时在你的路由器中未找到{cls.name}的部分依赖，\n"
                                               "具体见控制台，\n"
                                               "这可能时因为网速原因导致未能成功更新你的软件源列表，\n"
                                               f"你可以再次尝试下载，若多次失败请禁用{cls.name}功能！")

    @classmethod
    def check_opkg_install_error(cls, context: OPCContext, result: str):
        if 'Cannot install package nfs-utils' in result:
            AtcApi.call_wait(Message.error, "你的路由器系统缺少NFS的必要组件，\n"
                                            "且无法进行安装，解决此问题需要通过编译刷入支持你路由器型号且支持NFS功能的固件，\n"
                                            "如果你希望解决，请向相关维修人员/技术人员反馈如下信息：\n"
                                            "1.详细描述遇到的问题，将此界面截图发给相关人员\n"
                                            "2.路由器系统和架构信息，可以使用'检查路由器配置信息'脚本生成。\n"
                                            "暂时无法使用该功能")
            context.functions.nfs = False  # 禁用
            # context.report(ReportType.Error, "你的路由器系统缺少NFS的必要组件，\n"
            #                                  "且无法进行安装，解决此问题需要通过编译刷入支持你路由器型号且支持NFS功能的固件，\n"
            #                                  "如果你希望解决，请向相关维修人员/技术人员反馈如下信息：\n"
            #                                  "1.详细描述遇到的问题，将此界面截图发给相关人员\n"
            #                                  "2.路由器系统和架构信息，可以使用'检查路由器配置信息'脚本生成。")

    @classmethod
    def check_apt_install_error(cls, context: OPCContext, result: str):
        pass


_NFS_SERVICE = 'nfs-kernel-server.service'
_NFS_EXPORTS = '/etc/exports'

_NFS_ATTRS_DEFINES = {
    'rw_sync': ['rw', 'sync', 'no_root_squash']
}

OPENWRT_NFS_KMOD = 'kmod-fs-nfs'


class NFSError(Exception):
    def __init__(self, code, text):
        super().__init__(code, text)

    @property
    def code(self):
        return self.args[0]

    @property
    def text(self):
        return self.args[1]


class NFSCtl:
    """
    NFS控制工具类
    """

    @classmethod
    def get_attrs(cls, attr_name: str) -> str:
        return _NFS_ATTRS_DEFINES[attr_name]

    @classmethod
    def add(cls, path, host='*', attrs=None):
        """

        :param path: PATH
        :param host: HOST
        :param attrs: [] or str
        :return:
        """
        cls.remove(path, host)
        args = ['exportfs', f'{host}:{path}']
        if attrs:
            if isinstance(attrs, str):
                attrs = cls.get_attrs(attrs)
            attr = ','.join(attrs)
            args.extend(('-o', attr))
        cmd = ' '.join(args)
        rc, _, _ = ShellExec.sudo_exec(cmd)
        return rc == 0

    @classmethod
    def remove(cls, path: str, host='*'):
        args = ['exportfs', '-u', f'{host}:{path}']
        cmd = ' '.join(args)
        rc, _, _ = ShellExec.sudo_exec(cmd)
        return rc == 0

    @classmethod
    def list(cls):
        result = []
        for lien in cls.list_all():
            items = re.search('(.*?) (.*)\(.*\)', lien)
            if items:
                result.append(items.group(1).strip("'\" "))
        return result

    @classmethod
    def list_all(cls):
        _, out, _ = ShellExec.sudo_exec('exportfs -s')
        return out.splitlines()

    @classmethod
    def contain(cls, path, host=None):
        path = path.rstrip('/')
        result = False
        for lien in cls.list_all():
            items = re.search(r'(.*?) (.*)\(.*\)', lien)
            if items:
                _path = items.group(1).strip("'\" ").rstrip('/')
                _host = items.group(2).strip("'\" ").rstrip('/')
                if (path == _path) and (host is None or host == _host):
                    result = True
                    break
        return result

    @classmethod
    def start(cls):
        code, _, err = ShellExec.sudo_exec(f'systemctl start {_NFS_SERVICE}')
        if code != 0:
            raise NFSError(code, err)

    @classmethod
    def restart(cls):
        code, _, err = ShellExec.sudo_exec(f'systemctl restart {_NFS_SERVICE}')
        if code != 0:
            raise NFSError(code, err)

    @classmethod
    def stop(cls):
        code, _, err = ShellExec.sudo_exec(f'systemctl stop {_NFS_SERVICE}')
        if code != 0:
            raise NFSError(code, err)

    @classmethod
    def is_running(cls):
        rc, _, _ = ShellExec.exec(f"systemctl status {_NFS_SERVICE} | egrep 'active (.*?)'")
        return rc == 0

    @classmethod
    def ssh_mount(cls, path, host, point, ssh):
        # not mount.nfs use mount -t nfs
        result = ssh.exec_cmd([
            f'mount -t nfs -o nolock {host}:{path} {point}',
            f'echo $?',
        ], rm_lf=True)
        code = result.splitlines()[-1]
        return code == '0'

    @classmethod
    def ssh_umount(cls, point, ssh, *, host=None):
        if host:
            point = cls.ssh_mount_point(point, host, ssh)
            if point is None:
                return True
        result = ssh.exec_cmd([
            f'umount {point}',
            'echo $?'
        ],
            rm_lf=True)
        code = result.splitlines()[-1]
        return code == '0'

    @classmethod
    def ssh_mount_point(cls, path, host, ssh: SSHClientWarp):
        # 192.168.11.160:/tmp.*type nfs
        # 192.168.11.160:/tmp on /root/tmp type nfs (attr)
        nfs_path = f'{host}:{path.rstrip("/")}'
        cmd = f"mount | egrep '{nfs_path}/? on.*type nfs.*'"
        result = ssh.exec_cmd(cmd)
        if result:
            items = re.search(fr'%s/? on (.*?) type nfs.*' % nfs_path, result)
            if items:
                return items.group(1)
        return None

    @classmethod
    def ssh_mount_type(cls, point, host, ssh: SSHClientWarp):
        """
        检测指定NFS挂载点的类型
        :param point: 两种形式：挂在后的挂载点（host参数必须留空），或者时NFS文件系统的路径
        :param host: NFS文件系统主机
        :return: nfs type
        """
        # 192.168.11.160:/tmp.*type nfs
        # 192.168.11.160:/tmp on /root/tmp type nfs (attr)
        if host is None:
            point = point.rstrip('/')
            cmd = f"mount | egrep '.* on {point}/? type nfs.*'"
        else:
            path = point
            nfs_path = f'{host}:{path.rstrip("/")}'
            cmd = f"mount | egrep '{nfs_path}/? on.*type nfs.*'"
        result = ssh.exec_cmd(cmd)
        if result:
            items = re.search(fr'%s/? on .* type (nfs\d?) ' % nfs_path, result)
            if items:
                return items.group(1)
        return None

    @classmethod
    def mount(cls, path, host, point):
        rc, _, _ = ShellExec.sudo_exec(f'mount -t nfs -o nolock {host}:{path} {point}')
        return rc == 0

    @classmethod
    def umount(cls, point, *, host=None):
        if host:
            point = cls.mount_point(point, host)
            if point is None:
                return True
        rc, _, _ = ShellExec.sudo_exec(f'umount {point}')
        return rc == 0

    @classmethod
    def mount_point(cls, path, host):
        # 192.168.11.160:/tmp.*type nfs
        # 192.168.11.160:/tmp on /root/tmp type nfs (attr)
        nfs_path = f'{host}:{path.rstrip("/")}'
        cmd = f"mount | egrep '{nfs_path}/? on.*type nfs.*'"
        _, result, _ = ShellExec.exec(cmd)
        if result:
            items = re.search(fr'.* on (.*?) type nfs.*', result)
            if items:
                return items.group(1)
        return None

    @classmethod
    def mount_type(cls, point: str, host: str = None):
        """
        检测指定NFS挂载点的类型
        :param point: 两种形式：挂在后的挂载点（host参数必须留空），或者时NFS文件系统的路径
        :param host: NFS文件系统主机
        :return: nfs type
        """
        # 192.168.11.160:/tmp.*type nfs
        # 192.168.11.160:/tmp on /root/tmp type nfs (attr)
        if host is None:
            point = point.rstrip('/')
            cmd = f"mount | egrep '.* on {point}/? type nfs.*'"
        else:
            path = point
            nfs_path = f'{host}:{path.rstrip("/")}'
            cmd = f"mount | egrep '{nfs_path}/? on.*type nfs.*'"
        _, result, _ = ShellExec.exec(cmd)
        if result:
            items = re.search(fr'.* on .* type (nfs\d?) ', result)
            if items:
                return items.group(1)
        return None


def main():
    Utils.password = ' '
    ssh = SSHClientWarp()
    ssh.connect('192.168.11.1', 22, 'root', '')
    nfs_addr = '192.168.11.160'  # test addr
    nfs_path = '/tmp'
    point = '/root/tmp'
    ssh.path.makedirs(point)
    print(NFSCtl.ssh_mount(nfs_path, nfs_addr, point, ssh))
    print(NFSCtl.ssh_mount_point(nfs_path, nfs_addr, ssh))
    print(NFSCtl.ssh_umount(point, ssh))
    if NFSCtl.ssh_mount_point(nfs_path, nfs_addr, ssh) is None:
        print('ok')
        ssh.path.remove(point)


def main1():
    Utils.password = ' '
    NFSCtl.add('/tmp')
    print(NFSCtl.contain('/tmp'))

    NFSCtl.remove('/tmp')
    print(NFSCtl.is_running())


def main2():
    from modules.ui_manager.network_manager.packet_capture.openwrt.public.openwrt_utils import OpenwrtUtils

    Utils.password = ' '
    ssh = SSHClientWarp()
    ssh.connect('192.168.11.1', 22, 'root', '')
    print(OpenwrtUtils.get_router_ip(ssh))


if __name__ == '__main__':
    main2()
