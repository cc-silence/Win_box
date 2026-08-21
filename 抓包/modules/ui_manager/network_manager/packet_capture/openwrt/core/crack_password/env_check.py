import os
import time
import typing

from mlib.ssh_utils import SSHClientWarp
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_check_base import EnvCheckBase
from modules.ui_manager.network_manager.packet_capture.joblib import PCControlCodes, PCErrorCodes
from modules.ui_manager.network_manager.packet_capture.joblib.error import UbuntuVersion
from modules.ui_manager.network_manager.packet_capture.pkg_utils import OpkgPackageManager
from modules.ui_manager.network_manager.packet_capture.public.core import AbstractEnvironmentCheckJob
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_init import NFSEnvInit
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_init.wlan_env_init import WlanEnvInit
from modules.ui_manager.network_manager.packet_capture.public.pc_message import PCMessage


class OpenwrtCrackPasswordEnvironmentCheckJob(AbstractEnvironmentCheckJob):
    def job(self):
        pass
        # super().job()
    pass