from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_clean.env_clean_base import EnvCleanBase
from modules.ui_manager.network_manager.packet_capture.openwrt.public.nfs_ctl import NFSCtl
from modules.ui_manager.network_manager.packet_capture.public.ufw_utils import UfwUtils


class NFSEnvClean(EnvCleanBase):
    @classmethod
    def clean_env(cls, context: OPCContext):
        if not context.functions.nfs or not context.ssh_warp.active or not context.depends.nfs:  # 如果没有使用NFS
            return []

        from modules.ui_manager.network_manager.packet_capture.openwrt.public.openwrt_utils import OpenwrtUtils
        context.info("正在移除NFS挂载点")
        lcoal_ip = OpenwrtUtils.get_local_ip(context.ssh_warp)
        router_ip = OpenwrtUtils.get_router_ip(context.ssh_warp)
        local_dir = context.local_work_dir
        mount_point = NFSCtl.ssh_mount_point(local_dir,lcoal_ip,context.ssh_warp)
        if mount_point:
            NFSCtl.ssh_umount(mount_point, context.ssh_warp)
        if NFSCtl.contain(local_dir, router_ip):
            NFSCtl.remove(local_dir, router_ip)
        context.efficients.nfs = False
        context.success("NFS挂载点移除完成")

        context.info("设置防火墙为启用状态")
        UfwUtils.enable()
        context.success("防火墙已处于启用状态")
        return []
