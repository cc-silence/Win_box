from mlib.shell_exec import ShellExec
from modules.ui_manager.network_manager.packet_capture.joblib import PCErrorCodes, ReportType
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext
from modules.ui_manager.network_manager.packet_capture.openwrt.public.env_init.env_init_base import EnvInitBase
from modules.ui_manager.network_manager.packet_capture.openwrt.public.nfs_ctl import NFSCtl, OPENWRT_NFS_KMOD
from modules.ui_manager.network_manager.packet_capture.openwrt.public.openwrt_utils import OpenwrtUtils
from modules.ui_manager.network_manager.packet_capture.public.ufw_utils import UfwUtils


class NFSEnvInit(EnvInitBase):
    @classmethod
    def init_env(cls, context: OPCContext):
        error_codes = []
        if not context.functions.nfs or not context.ssh_warp.active or not context.depends.nfs:
            cls.check_memory(context)
            return error_codes

        if not context.supports.nfs:
            context.report(ReportType.Warning, "你的路由器不支持NFS文件共享！\n"
                                               "已自动禁用NFS文件共享功能\n"
                                               f"原因是你的路由器没有集成：{OPENWRT_NFS_KMOD}模块")
            return error_codes

        from modules.ui_manager.network_manager.packet_capture.openwrt.public.openwrt_utils import OpenwrtUtils
        ssh = context.ssh_warp

        context.info("设置防火墙为禁用状态")
        UfwUtils.disable()
        context.success("防火墙已处于禁用状态")

        context.info("正在设置NFS共享文件夹")
        lcoal_ip = OpenwrtUtils.get_local_ip(context.ssh_warp)
        router_ip = OpenwrtUtils.get_router_ip(context.ssh_warp)
        local_dir = context.local_work_dir
        remote_dir = context.remote_work_dir

        if not lcoal_ip:  # 如果IP获取失败
            error_codes.append(PCErrorCodes.PublicGetLocalRouteIPError)
        if not router_ip:
            error_codes.append(PCErrorCodes.PublicGetRouteIPError)
        if error_codes:
            context.error("NFS共享文件夹设置失败")
            return error_codes

        ShellExec.exec(f"mkdir -p '{local_dir}'")
        ssh.path.makedirs(remote_dir)
        for _ in range(3):  # 尝试创建三次NFS共享
            if NFSCtl.contain(local_dir, router_ip):
                break
            NFSCtl.add(local_dir, router_ip, 'rw_sync')
        if NFSCtl.contain(local_dir, router_ip):
            for _ in range(3):  # 尝试创建三次NFS共享
                if NFSCtl.ssh_mount(local_dir, lcoal_ip, remote_dir, ssh):
                    break
            if not NFSCtl.ssh_mount_point(local_dir, lcoal_ip, ssh):
                NFSCtl.remove(local_dir, router_ip)
                error_codes.append(PCErrorCodes.PublicNFSMountFailed)
        else:
            error_codes.append(PCErrorCodes.PublicNFSAddFailed)
        context.efficients.nfs = not bool(error_codes)
        if error_codes:
            context.error("NFS共享文件夹设置失败")
        else:
            context.success("NFS共享文件夹设置成功")

        return error_codes

    @staticmethod
    def check_memory(context):
        if context.ssh_warp.active:
            memory = OpenwrtUtils.get_memory_info(context)['total']
            if memory <= 32:
                context.report(ReportType.Warning, "路由器内存小于32M，请注意抓包时长！")

