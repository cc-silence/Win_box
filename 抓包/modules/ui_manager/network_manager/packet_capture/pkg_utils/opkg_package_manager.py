from mlib.file_tool import unique_filename
from mlib.loginfo import get_logger_safe
from mlib.shell_exec import ShellExec
from modules.ui_manager.network_manager.packet_capture.joblib import PCMessageBase
from modules.ui_manager.network_manager.packet_capture.pkg_utils import AbstractPackageManagement

LOG = get_logger_safe('pkg_utils')


class OpenWrtDownloadWarning(Warning):
    pass


class OpkgPackageManager(AbstractPackageManagement):
    def __init__(self, ssh_warp):
        self.__ssh_warp = ssh_warp

    @property
    def ssh_client(self):
        return self.__ssh_warp

    def is_installed(self, package):

        result = self.ssh_client.exec_cmd(f'opkg list-installed {package}')
        is_installed = package in result
        LOG.info("检测opkg包%s:%s" % (package, "已安装" if is_installed else "未安装"))
        return package in result

    def update_list(self):
        ssh = self.ssh_client

        LOG.info("更新opkg软件源")
        result = ssh.exec_cmd('opkg update')
        LOG.info("更新opkg软件源结果：%s" % result)

    def download(self, packages, dist):
        ssh = self.ssh_client
        LOG.info(f"下载opkg包：{packages}")
        download_packages = []
        remote_dir = ssh.path.unique_filename('~', 'opkg_packages')
        ssh.path.makedirs(remote_dir)
        result = ssh.exec_cmd([
            f'cd {remote_dir} >/dev/null 2>/dev/null',
            f'opkg download {packages} >/dev/null 2>/dev/null',
            f'echo $?'
        ], rm_lf=True)

        if result == '':
            ssh.path.remove(remote_dir)
            info = 'openwrt源里没有对应的包'
            LOG.info(f"opkg包下载失败：{info}")
            raise OpenWrtDownloadWarning(info)

        if result == '0':
            tmp_dir = unique_filename('/tmp', 'openwrt_packages').rstrip('/')
            sftp = ssh.open_sftp()
            sftp.get(remote_dir, tmp_dir, merge=True)
            ShellExec.sudo_exec(f'mv {tmp_dir}/* {dist} && rm -rf {tmp_dir}')
            ssh.path.remove(remote_dir)
            LOG.info(f"opkg包下载完成")
            return True, download_packages
        LOG.error(f"opkg包下载失败：{download_packages}")
        return False, download_packages

    def fix_broken(self):
        pass

    def contain_packages(self, packages):
        result = []
        for package in packages:
            _result = self.ssh_client.exec_cmd(f'opkg list {package}')
            is_found = package in _result
            if not is_found:
                result.append(package)
        return result


class OpkgUtils:
    @classmethod
    def adjust_opkg_http_conf(cls, opkg):
        ssh = opkg.ssh_client
        ssh.exec_cmd("sed -i 's#https://#http://#' /etc/opkg/customfeeds.conf")
        ssh.exec_cmd("sed -i 's#https://#http://#' /etc/opkg/distfeeds.conf")

    @classmethod
    def ensure_openssh_sftp_server(cls, opkg):
        ssh = opkg.ssh_client
        if not opkg.is_installed('openssh-sftp-server'):
            ssh.exec_cmd('opkg install openssh-sftp-server')
