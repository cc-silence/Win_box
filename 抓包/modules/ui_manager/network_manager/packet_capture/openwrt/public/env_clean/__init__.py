from modules.ui_manager.network_manager.packet_capture.joblib import JobPool
from modules.ui_manager.network_manager.packet_capture.joblib.job import JobPoolAction, FunctionAction
from .wlan_env_clean import WlanEnvClean
from .nfs_env_clean import NFSEnvClean


class JobPoolCleanAction(FunctionAction):
    def __init__(self):
        super().__init__(self._call)

    def _call(self, job_pool: JobPool):
        context = job_pool.context
        self.stop_memory_clean_job(context)
        WlanEnvClean.clean_env(context)
        NFSEnvClean.clean_env(context)

    def stop_memory_clean_job(self, context):
        jobs = context.find_jobs('MemoryCleanJob')
        for job in jobs:
            job.stop()
            job.wait()
