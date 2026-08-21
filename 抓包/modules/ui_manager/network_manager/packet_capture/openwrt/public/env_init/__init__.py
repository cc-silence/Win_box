from modules.ui_manager.network_manager.packet_capture.joblib import JobPool
from modules.ui_manager.network_manager.packet_capture.joblib.job import FunctionAction
from .wlan_env_init import WlanEnvInit
from .nfs_env_init import NFSEnvInit
from ..memory_clean_job import MemoryCleanJob


class JobPoolInitAction(FunctionAction):
    def __init__(self):
        super().__init__(self._call)

    def _call(self, job_pool: JobPool):
        context = job_pool.context
        job = MemoryCleanJob(context)
        job.start()
