from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_clean.env_clean_base import EnvCleanBase
from modules.ui_manager.network_manager.packet_capture.openwrt.public.openwrt_utils import OpenwrtUtils


class WlanEnvClean(EnvCleanBase):
    @classmethod
    def clean_env(cls, context:OPCContext):

        error_codes = []
        if not context.ssh_warp.active:
            return error_codes
        # 清理监听热点
        OpenwrtUtils.clear_monitor(context)
        OpenwrtUtils.clear_memory(context)
        return error_codes
