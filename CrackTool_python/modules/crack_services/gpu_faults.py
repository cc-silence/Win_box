"""Classify device failures without treating an incomplete job as exhausted."""

import re


_MEMORY = re.compile(r"(?i)(?:out[ _]of[ _]memory|not enough[^\n]*memory|"
                     r"insufficient[^\n]*memory|CL_MEM_OBJECT_ALLOCATION_FAILURE)")
_DEVICE = re.compile(r"(?i)(?:illegal[ _]address|launch[ _]timeout|device[^\n]*(?:lost|unavailable)|"
                     r"CL_OUT_OF_RESOURCES|CUDA_ERROR_LAUNCH_FAILED|HIP_ERROR_LAUNCH_FAILURE|"
                     r"temperature[^\n]*(?:abort|exceed)|watchdog[^\n]*abort)")


def classify_gpu_fault(text):
    if _DEVICE.search(text):
        return "gpu_device"
    if _MEMORY.search(text):
        return "gpu_memory"
    return ""
