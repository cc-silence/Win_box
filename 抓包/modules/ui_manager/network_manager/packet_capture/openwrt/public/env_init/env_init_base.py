from abc import abstractmethod

from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext


class EnvInitBase:
    @classmethod
    @abstractmethod
    def init_env(cls, context:OPCContext):
        error_codes = []
        return error_codes
