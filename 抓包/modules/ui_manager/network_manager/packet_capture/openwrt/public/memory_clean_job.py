import time

from modules.ui_manager.network_manager.packet_capture.joblib import Job, PCControlCodes, ReportType
from modules.ui_manager.network_manager.packet_capture.openwrt.public.openwrt_utils import OpenwrtUtils


class MemoryCleanJob(Job):
    """
    内存清理与检测作业，每隔15秒检测释放一次内存
    """
    name = 'MemoryCleanJob'

    def job(self):
        memory_limit = self.context.memory_limit
        timeout = 0
        while self.is_running():
            if self.status == self.JobStatus.WaitStop:
                break
            time.sleep(1)
            timeout += 1
            if timeout >= 15:
                OpenwrtUtils.clear_memory(self.context, quiet=True)
                available = OpenwrtUtils.get_memory_info(self.context)['available']
                if available <= memory_limit:  # 内存过小停止抓包
                    self.context.report(ReportType.Warning, f"当前路由器可用内存小于最小内存{memory_limit}MB，"
                                                            f"停止抓包，\n已经抓到的包仍然可以拷贝使用！")
                    self.context.control(PCControlCodes.StopAllJob)
                    break
                timeout = 0
