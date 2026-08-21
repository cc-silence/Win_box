from modules.ui_manager.network_manager.packet_capture.joblib import PCErrorCodes
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_init.env_init_base import EnvInitBase
from modules.ui_manager.network_manager.packet_capture.openwrt.public.openwrt_utils import OpenwrtUtils


class WlanEnvInit(EnvInitBase):
    @classmethod
    def init_env(cls, context:OPCContext):
        if not context.ssh_warp.active:
            return []
        error_codes = []
        # 设置天线为监听模式
        OpenwrtUtils.clear_monitor(context)
        OpenwrtUtils.add_monitor(context)
        OpenwrtUtils.clear_memory(context)

        # 检测wlan监听设备
        wlans = OpenwrtUtils.scan_interface(context)
        if wlans:
            context.interface = wlans[0]
        else:
            # 监听热点创建失败？
            error_codes.append(PCErrorCodes.OpenwrtSetMonitorFailed)
        return error_codes
