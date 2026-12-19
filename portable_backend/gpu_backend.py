"""NVIDIA's documented NVML interface. Construction/probing is READ-ONLY.

The upstream clock-offset wrapper drops NVML return values, so those two calls
explicitly check the C API result before trusting any data.
"""
import ctypes
import datetime as dt
import os

import pynvml as n


def enumerate_devices():
    n.nvmlInit()
    try:
        result = []
        for i in range(n.nvmlDeviceGetCount()):
            try:
                h = n.nvmlDeviceGetHandleByIndex(i)
                result.append({"index": i, "uuid": n.nvmlDeviceGetUUID(h), "name": n.nvmlDeviceGetName(h)})
            except n.NVMLError:
                continue
        return result
    finally:
        n.nvmlShutdown()


class NvidiaGPU:
    def __init__(self, uuid=None):
        n.nvmlInit()
        try:
            self.handle = n.nvmlDeviceGetHandleByUUID(uuid) if uuid else n.nvmlDeviceGetHandleByIndex(0)
            self.uuid = n.nvmlDeviceGetUUID(self.handle)
        except Exception:
            n.nvmlShutdown()
            raise

    def offset(self, domain, value=None):
        info = n.c_nvmlClockOffset_t()
        info.version, info.type, info.pstate = n.nvmlClockOffset_v1, domain, n.NVML_PSTATE_0
        if value is not None:
            info.clockOffsetMHz = value
        fn = n._nvmlGetFunctionPointer("nvmlDeviceGetClockOffsets" if value is None else "nvmlDeviceSetClockOffsets")
        n._nvmlCheckReturn(fn(self.handle, ctypes.byref(info)))
        return {"current": info.clockOffsetMHz, "min": info.minClockOffsetMHz, "max": info.maxClockOffsetMHz}

    def probe(self):
        h = self.handle
        def optional(fn, *args):
            try:
                return fn(h, *args)
            except n.NVMLError:
                return None
        memory = n.nvmlDeviceGetMemoryInfo(h)
        watts = optional(n.nvmlDeviceGetPowerUsage)
        value = {"available": True, "sampled_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                 "uuid": self.uuid, "name": n.nvmlDeviceGetName(h), "driver": n.nvmlSystemGetDriverVersion(),
                 "temperature_c": n.nvmlDeviceGetTemperature(h, n.NVML_TEMPERATURE_GPU),
                 "utilization_percent": getattr(optional(n.nvmlDeviceGetUtilizationRates), "gpu", None),
                 "core_clock_mhz": optional(n.nvmlDeviceGetClockInfo, n.NVML_CLOCK_GRAPHICS),
                 "memory_clock_mhz": optional(n.nvmlDeviceGetClockInfo, n.NVML_CLOCK_MEM),
                 "power_w": watts/1000 if watts is not None else None, "elevated": bool(ctypes.windll.shell32.IsUserAnAdmin()) if os.name == "nt" else False,
                 "vram_used_bytes": memory.used, "vram_total_bytes": memory.total,
                 "pstate": "P"+str(optional(n.nvmlDeviceGetPerformanceState)),
                 "capabilities": {}, "source": "NVIDIA NVML; checked driver return codes"}
        for name, fn in [("core_offset", lambda: self.offset(n.NVML_CLOCK_GRAPHICS)),
                         ("memory_offset", lambda: self.offset(n.NVML_CLOCK_MEM)),
                         ("power", lambda: {"current_w": n.nvmlDeviceGetPowerManagementLimit(h)/1000,
                                            "default_w": n.nvmlDeviceGetPowerManagementDefaultLimit(h)/1000,
                                            "limits_w": [x/1000 for x in n.nvmlDeviceGetPowerManagementLimitConstraints(h)]}),
                         ("fans", lambda: {"limits_percent": n.nvmlDeviceGetMinMaxFanSpeed(h),
                                           "values": [{"index": i, "duty": n.nvmlDeviceGetFanSpeed_v2(h,i),
                                                       "target_duty": n.nvmlDeviceGetTargetFanSpeed(h,i),
                                                       "policy": n.nvmlDeviceGetFanControlPolicy_v2(h,i)}
                                                      for i in range(n.nvmlDeviceGetNumFans(h))]})]:
            try:
                value[name] = fn()
                value["capabilities"][name] = {"readback_supported": True, "writes_live_verified": False}
            except n.NVMLError as error:
                value["capabilities"][name] = {"readback_supported": False, "error": str(error), "writes_live_verified": False}
        return value

    def set_offset(self, field, value):
        if field not in {"core_offset_mhz", "memory_offset_mhz"}:
            raise ValueError("Unknown clock domain")
        self.offset(n.NVML_CLOCK_GRAPHICS if field == "core_offset_mhz" else n.NVML_CLOCK_MEM, value)

    def set_power(self, watts):
        n.nvmlDeviceSetPowerManagementLimit(self.handle, round(watts*1000))

    def set_fans(self, duty=None):
        for i in range(n.nvmlDeviceGetNumFans(self.handle)):
            if duty is None:
                n.nvmlDeviceSetDefaultFanSpeed_v2(self.handle, i)
            else:
                n.nvmlDeviceSetFanSpeed_v2(self.handle, i, duty)

    def close(self):
        n.nvmlShutdown()
