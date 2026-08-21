import getpass
import os
import time
import traceback

from mlib.shell_exec import ShellExec
from modules.ui_manager.network_manager.packet_capture.openwrt.core.pmkid import OpenwrtPmkidEnvCheck
from modules.ui_manager.network_manager.packet_capture.openwrt.core.reaver import OpenwrtReaverEnvCheck
from modules.ui_manager.network_manager.packet_capture.openwrt.core.tcpdump import OpenwrtTcpdumpEnvCheck
from modules.ui_manager.network_manager.packet_capture.core.pmkid_base import AbstractPmkidDownloadJob, \
    AbstractPmkidInstallJob

from modules.ui_manager.network_manager.packet_capture.joblib import PCErrorCodes, PCControlCodes, ReportType
from modules.ui_manager.network_manager.packet_capture.joblib.error import filtration_packages
from modules.ui_manager.network_manager.packet_capture.pkg_utils import PackageManagerFactory, PackageManagerType, \
    OpkgUtils
from modules.ui_manager.network_manager.packet_capture.public.core import AbstractWebCheckJob
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.openwrt.public.nfs_ctl import NFSEnvCheck
from modules.ui_manager.network_manager.packet_capture.openwrt.public.ssh import SSHLogin
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage
from modules.ui_manager.network_manager.packet_capture.public.work_dir import WorkDirFactory

# 检测路由器闪存发小
_check_flash = """
check_flash(){
api=$(dmesg |grep spi)
nand=$(dmesg |grep nand)

if [ "$(echo $api)" != "" ]
then
    memory=$(dmesg |grep spi |grep Kbytes)
    mem=$(echo $memory | awk -F ',' '{print $1}')
    
    echo $mem | grep '8192' &>/dev/null
    if [ "$(echo $?)" == "0" ]; then
	echo "8MB"
	fi
	
	echo $mem | grep '16384' &>/dev/null
    if [ "$(echo $?)" == "0" ]; then
	echo "16MB"
	fi
	
fi



if [ "$(echo $nand)" != "" ]
then
    mem=$(dmesg |grep nand |grep 'MiB,' | awk -F ',' '{print $1}' | awk -F 'nand:' '{print $2}')
    
    echo $mem | grep '128' &>/dev/null
    if [ "$(echo $?)" == "0" ]; then
	echo "128MB"
	fi
	
	echo $mem | grep '256' &>/dev/null
    if [ "$(echo $?)" == "0" ]; then
	echo "256MB"
	fi
	
	echo $mem | grep '512' &>/dev/null
    if [ "$(echo $?)" == "0" ]; then
	echo "512MB"
	fi
	
	echo $mem | grep '1024' &>/dev/null
    if [ "$(echo $?)" == "0" ]; then
	echo "1024MB"
	fi

fi
}
check_flash
"""


class OpenwrtWebCheckJob(AbstractWebCheckJob):
    name = 'OpenwrtWebCheckJob'
    context: OPCContext

    def job(self):
        context = self.context
        if not self.web_testing_by_domestic(context):
            error_codes = [PCErrorCodes.PublicNoWeb]
            context.control(PCControlCodes.StopAllJob)
            context.send_message(error_codes, PCMessage.ErrorCodes)

            while True:
                if self.status != self.JobStatus.Running:
                    break
                time.sleep(0.1)

    @classmethod
    def web_testing_by_domestic(cls, context):
        """
        测试内网连接状态
        :return:
        """
        try:
            baidu_text = context.exec_cmd('ping -W 2 -c 2 baidu.com  >/dev/null 2>/dev/null; echo $?', rm_lf=True)
            # baidu_text = context.exec_cmd('curl baidu.com >/dev/null 2>/dev/null;echo $?', rm_lf=True)
            if baidu_text == '0':
                return True
        except Exception as e:
            traceback.print_exc()
        return False


EnvCheckUtilsList = [
    OpenwrtPmkidEnvCheck,
    OpenwrtTcpdumpEnvCheck,
    OpenwrtReaverEnvCheck,
    NFSEnvCheck,
]


class OpenwrtDependDownloadJob(AbstractPmkidDownloadJob):
    """
    下载任务
    """
    name = 'OpenwrtDependDownloadJob'
    context: OPCContext

    def opkg_download(self, packages, dist):
        context = self.context

        # 创建opkg包管理器实例
        factory = PackageManagerFactory()
        opkg = factory.create(PackageManagerType.Opkg, self.context.ssh_warp)

        # 调整opkg配置文件为http
        context.text('调整opkg软件源列表为http协议')
        OpkgUtils.adjust_opkg_http_conf(opkg)

        # 更新opkg软件源列表
        context.text('更新opkg软件源列表')
        opkg.update_list()
        undiscovered_packages = opkg.contain_packages(packages)
        if undiscovered_packages:
            packages = list(set(packages).difference(undiscovered_packages))

        # 确保openwrt系统安装了openssh-server
        context.text('确保openwrt安装了sftp服务')

        OpkgUtils.ensure_openssh_sftp_server(opkg)

        # 下载opkg包
        context.info('正在下载：抓包的Openwrt依赖')
        try:
            code, download_packages = opkg.download(' '.join(packages), dist)
        except Warning as warn:
            code, download_packages = False, packages
            self.context.error(str(warn))
        return code, download_packages, undiscovered_packages

    def _check_download_dir(self, package_dir):
        """
        检测用户是否设置了无效的下载目录
        :param package_dir:
        :return: 如果目录无效则返回True
        """
        context = self.context
        if not os.path.exists(package_dir) or not package_dir:
            context.report(ReportType.Warning, '请设置一个有效的安装包储存目录！')
            context.control(PCControlCodes.StopAllJob)
            return True
        return False

    def _create_download_dir(self, package_dir):
        """
        创建下载目录
        :param package_dir: 用户设置的下载储存总路径
        """
        ubuntu_package_dir = os.path.join(package_dir, 'ubuntu-packages')
        openwrt_package_dir = os.path.join(package_dir, 'openwrt-packages')
        if not os.path.exists(ubuntu_package_dir):
            ShellExec.sudo_exec(f'mkdir -p {ubuntu_package_dir}')
        if not os.path.exists(openwrt_package_dir):
            ShellExec.sudo_exec(f'mkdir -p {openwrt_package_dir}')
        return ubuntu_package_dir, openwrt_package_dir

    def _clear_download_dir(self, package_dir):
        """
        清理下载目录
        :param package_dir: 用户设置的下载储存总路径
        """
        # 检测创建下载包储存目录
        ubuntu_package_dir = os.path.join(package_dir, 'ubuntu-packages')
        openwrt_package_dir = os.path.join(package_dir, 'openwrt-packages')
        ShellExec.sudo_exec(f"rm -f {ubuntu_package_dir}/*.deb")
        ShellExec.sudo_exec(f"rm -f {ubuntu_package_dir}/*.tar.gz")
        ShellExec.sudo_exec(f"rm -f {ubuntu_package_dir}/*.gz")
        ShellExec.sudo_exec(f"rm -f {openwrt_package_dir}/*.ipk")

    def get_apt_depend(self):
        result = []
        for env_check in EnvCheckUtilsList:
            if env_check.use(self.context):
                result.extend(env_check.get_apt_dependent(self.context))
        return list(set(result))

    def get_opkg_depend(self):
        result = []
        for env_check in EnvCheckUtilsList:
            if env_check.use(self.context):
                result.extend(env_check.get_opkg_dependent(self.context))
        return list(set(result))

    def check_package(self, package_dirs):
        result = True
        for env_check in EnvCheckUtilsList:
            if env_check.use(self.context):
                result &= env_check.check_package(self.context, package_dirs)
        return result

    def job(self):
        context = self.context
        package_dir: str = context.install_package_dir.rstrip('/')

        # 检测下载包储存目录是否有效
        if self._check_download_dir(package_dir):
            return

        # 创建下载目录
        ubuntu_package_dir, openwrt_package_dir = self._create_download_dir(package_dir)

        # 检测创建下载包储存目录

        is_complete = self.check_package([ubuntu_package_dir, openwrt_package_dir])
        if is_complete:
            context.report(ReportType.Info, '检测到依赖包已经存在，取消下载。')
            return

        #  清理下载目录
        self._clear_download_dir(package_dir)

        apt_failed_packages = []
        opkg_failed_packages = []
        # 下载依赖
        if self.status == self.JobStatus.Running:
            apt_packages = filtration_packages(self.get_apt_depend(), ubuntu_package_dir)
            # 下载APT包
            if apt_packages:
                ok_download, _, undiscovered_packages = self.apt_download(apt_packages, ubuntu_package_dir)
                apt_failed_packages.extend(filtration_packages(apt_packages, ubuntu_package_dir))

                # 检查是否存在未找到的包
                for env_check in EnvCheckUtilsList:
                    if not env_check.use(context):
                        continue
                    env_check.check_apt_support(context, undiscovered_packages)

                if not apt_failed_packages:
                    if undiscovered_packages:
                        context.success('下載完成：抓包依賴：Ubuntu，部分功能在此设备不受支持！')
                    else:
                        context.success('下載完成：抓包依賴：Ubuntu')

                else:
                    context.error('下載失敗：抓包依賴：Ubuntu')


            # 下载Opkg（路由器）包
            opkg_packages = filtration_packages(self.get_opkg_depend(), openwrt_package_dir)
            if opkg_packages:
                ok_download, _, undiscovered_packages = self.opkg_download(opkg_packages, openwrt_package_dir)
                opkg_failed_packages.extend(filtration_packages(opkg_packages, openwrt_package_dir))

                # 检查是否存在未找到的包
                # for env_check in EnvCheckUtilsList:
                #     if not env_check.use(context):
                #         continue
                #     env_check.check_opkg_support(context, undiscovered_packages)
                #
                # if not opkg_failed_packages:
                #     if undiscovered_packages:
                #         context.success('下載完成：抓包依賴：Openwrt，部分功能在此设备不受支持！')
                #     else:
                #         context.success('下載完成：抓包依賴：Openwrt')
                # else:
                #     context.error('下載失敗：抓包依賴：Openwrt')

        username = getpass.getuser()
        ShellExec.chown(username, package_dir)
        ShellExec.chmod('777', package_dir)

        # 检测是否下载完成
        if not apt_failed_packages and not opkg_failed_packages:
            context.report(ReportType.Info, '下载成功\n请及时断开网络连接！')

        else:  # 下载失败
            context.report(ReportType.Error, '下载失败！')
            if apt_failed_packages:
                self.context.error(f"如下apt包下载失败：{apt_failed_packages}")
            if opkg_failed_packages:
                self.context.error(f"路由器缺少如下opkg包：{opkg_failed_packages}")
            context.control(PCControlCodes.StopAllJob)


class OpenwrtDependInstallJob(AbstractPmkidInstallJob):
    """
    安装任务
    """
    name = 'OpenwrtDependInstallJob'
    context: OPCContext

    # package folder struct
    # packages
    # -- ubuntu-packages
    # -- openwrt-packages

    def check_install(self):
        result = True
        for env_check in EnvCheckUtilsList:
            if env_check.use(self.context):
                result &= env_check.check_install(self.context)
        return result

    def check_package(self, package_dirs):
        result = True
        for env_check in EnvCheckUtilsList:
            if env_check.use(self.context):
                result &= env_check.check_package(self.context, package_dirs)
        return result

    def check_opkg_install_errors(self, result):
        for env_check in EnvCheckUtilsList:
            if env_check.use(self.context):
                env_check.check_opkg_install_error(self.context, result)

    def check_apt_install_errors(self, result):
        for env_check in EnvCheckUtilsList:
            if env_check.use(self.context):
                env_check.check_apt_install_error(self.context, result)

    def job(self):
        context: OPCContext = self.context
        ssh_warp = context.ssh_warp
        package_dir: str = context.install_package_dir.rstrip('/')

        # 检测下载包储存目录是否有效
        if not package_dir or not os.path.exists(package_dir):
            context.report(ReportType.Warning, '请设置一个有效的安装包储存目录！')
            context.control(PCControlCodes.StopAllJob)
            return

        # 检查安装包目录是否存在
        ubuntu_package_dir = os.path.join(package_dir, 'ubuntu-packages')
        openwrt_package_dir = os.path.join(package_dir, 'openwrt-packages')

        package_dirs = []
        if os.path.exists(ubuntu_package_dir):
            package_dirs.append(ubuntu_package_dir)
            # context.report(ReportType.Warning, '安装包中缺少: ubuntu_packages 文件夹')
            # context.control(PCControlCodes.StopAllJob)
            # return
        else:
            ubuntu_package_dir = None
        if os.path.exists(openwrt_package_dir):
            package_dirs.append(openwrt_package_dir)
            # context.report(ReportType.Warning, '安装包中缺少: openwrt_packages 文件夹')
            # context.control(PCControlCodes.StopAllJob)
            # return
        else:
            openwrt_package_dir = None
        if not package_dirs:
            context.report(ReportType.Warning, '安装包中缺少: ubuntu_packages 或 openwrt_packages 文件夹')
            context.control(PCControlCodes.StopAllJob)
            return
        # 检测下载的包是否完整
        is_complete = self.check_package(package_dirs)
        if not is_complete:
            context.report(ReportType.Error, '下载的包存在缺失，请检查补全缺失的包，或尝试手动安装！')
            context.control(PCControlCodes.StopAllJob)
            return
        if ubuntu_package_dir and os.listdir(ubuntu_package_dir):
            context.info(f'正在执行:DEBIAN_FRONTEND=noninteractive dpkg --force-confold -i {ubuntu_package_dir}/*.deb')
            # DEBIAN_FRONTEND=noninteractive dpkg --force-confold
            rc, stdout, stderr = ShellExec.sudo_exec(
                f'DEBIAN_FRONTEND=noninteractive dpkg --force-confold -i {ubuntu_package_dir}/*.deb')
            if rc:
                print("========安装deb包======")
                print(stdout)
                print('++')
                print(stderr)
                print('++')
                print(rc)
                print("======================")
        if openwrt_package_dir and os.listdir(openwrt_package_dir):
            # 上传依赖包到路由器并安装
            context.info(f'正在安装:OpenWrt抓包依赖')
            work_dir = WorkDirFactory().create(self.context.local_work_dir,
                                               self.context.remote_work_dir,
                                               self.context.ssh_warp, self.context.fs_type)

            temp_op_dir = os.path.join(work_dir.remote_dir, 'openwrt-packages')
            ssh_warp.path.remove(temp_op_dir)
            ssh_warp.path.makedirs(temp_op_dir)
            try:
                if not ssh_warp.active:
                    SSHLogin(self.context)()
                    if not ssh_warp.active:
                        context.report(ReportType.Error, '路由器掉线，请重新连接！')
                        context.control(PCControlCodes.StopAllJob)
                        return
                sftp_client = ssh_warp.open_sftp()
                if os.listdir(openwrt_package_dir):
                    sftp_client.put(openwrt_package_dir, temp_op_dir, merge=True)
                    code = f"""
    cd {temp_op_dir} &> /dev/null
    opkg install *.ipk
    cd .. &> /dev/null
    rm -rf {temp_op_dir} &> /dev/null
    """
                    result = ssh_warp.exec_cmd(code, rm_lf=True)
                    # No space left on device.
                    if 'No space left on device.' in result:
                        flash_size = ssh_warp.exec_cmd(_check_flash, rm_lf=True)
                        self.context.report(ReportType.Error, "路由器抓包依赖安装失败，\n"
                                                              "可能是因为路由器闪存空间较小，\n"
                                                              "更换更大路由器闪存可以解决此问题，\n"
                                                              "你也可以尝试优化路由器的固件以腾出部分空间来安装抓包依赖，\n"
                                                              f"当前路由器Flash(闪存)大小为: {flash_size}")
                    self.check_opkg_install_errors(result)

            except Exception as e:
                print(e)
                context.error(f'打开sftp服务失败，可能你的路由器没有安装sftp。\n'
                              f'您可以使用此路由器下载一次安装包，便能自动安装,\n'
                              f'或者手动安装 openssh-sftp-server.')
            work_dir.destroy()
        if self.check_install():
            context.report(ReportType.Info, '安装完成')
        else:
            context.report(ReportType.Error, '安装失败，可能存在缺失的包，请检查补全缺失的包，或尝试手动安装！')
            context.control(PCControlCodes.StopAllJob)
