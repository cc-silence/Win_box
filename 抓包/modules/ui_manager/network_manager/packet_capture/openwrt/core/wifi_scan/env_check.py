__all__ = [
    'OpenwrtWifiScanEnvCheck',
    'OpenwrtWifiScanEnvironmentCheckJob',
]

import os
import time
import typing

from mlib.ssh_utils import SSHClientWarp
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_check_base import EnvCheckBase
from modules.ui_manager.network_manager.packet_capture.joblib import PCErrorCodes, PCControlCodes
from modules.ui_manager.network_manager.packet_capture.pkg_utils import PackageManagerFactory
from modules.ui_manager.network_manager.packet_capture.public.core import AbstractEnvironmentCheckJob
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_init import NFSEnvInit
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_init.wlan_env_init import WlanEnvInit
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage
from modules.ui_manager.network_manager.packet_capture.openwrt.public.context import OPCContext


class _OpenwrtWifiScanVersion:
    # {'Status: install hold installed', 'Status: install user installed'}

    @staticmethod
    def aircrack_ng(context: OPCContext):
        factory = PackageManagerFactory()
        opkg = factory.create('opkg', context.ssh_warp)
        return opkg.is_installed('aircrack-ng')


class OpenwrtWifiScanEnvCheck(EnvCheckBase):
    name = "WiFi扫描"
    apt_packages = []
    opkg_packages = ['aircrack-ng']

    @classmethod
    def use(cls, context: OPCContext):
        return True

    @classmethod
    def get_apt_dependent(cls, context: OPCContext):
        return []

    @classmethod
    def get_opkg_dependent(cls, context: OPCContext):
        result = []
        aircrack_ng = _OpenwrtWifiScanVersion.aircrack_ng(context)
        if not aircrack_ng:
            result.append('aircrack-ng')
        return result

    @classmethod
    def check_environmental(cls, context: OPCContext) -> typing.List[PCErrorCodes]:

        ssh_warp: SSHClientWarp = context.ssh_warp
        error_codes = []

        # 优先检查ssh客户端是否正常登录
        if not ssh_warp.active:
            error_codes.append(PCErrorCodes.OpenwrtSSHNoLogin)
            return error_codes

        # 检测其他项
        if not os.path.exists(context.save_dir):
            # 保存目录不存在
            error_codes.append(PCErrorCodes.PublicNoSaveDirectory)
        if not cls.check_install(context):
            error_codes.append(PCErrorCodes.PublicNoTcpdump)
        return error_codes


class OpenwrtWifiScanEnvironmentCheckJob(AbstractEnvironmentCheckJob):
    name = "OpenwrtWifiScanEnvironmentCheckJob"
    context: OPCContext

    def job(self):
        context: OPCContext = self.context
        context.info('开始检测运行环境')

        # 检测网卡，保存目录，抓包依赖软件是否符合要求
        error_codes = OpenwrtWifiScanEnvCheck.check_environmental(context)
        if error_codes:
            context.control(PCControlCodes.StopAllJob)
            context.send_message(error_codes, PCMessage.ErrorCodes)
            while True:
                if self.status != self.JobStatus.Running:
                    break
                time.sleep(0.1)
                return
        error_codes.extend(WlanEnvInit.init_env(context))
        error_codes.extend(NFSEnvInit.init_env(context))

        if error_codes:
            context.control(PCControlCodes.StopAllJob)
            context.send_message(error_codes, PCMessage.ErrorCodes)

            while True:
                if self.status != self.JobStatus.Running:
                    break
                time.sleep(0.1)

        context.success('运行环境检测完成')
