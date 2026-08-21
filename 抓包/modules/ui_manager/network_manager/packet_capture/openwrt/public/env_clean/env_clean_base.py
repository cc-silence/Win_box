from abc import abstractmethod

from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext


class EnvCleanBase:
    @classmethod
    @abstractmethod
    def clean_env(cls, context: OPCContext):
        error_codes = []
        return error_codes
