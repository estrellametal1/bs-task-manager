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


def _safe_nvml(fn, *args):
    try:
        value = fn(*args)
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return value
    except Exception:
        return None


def _probe_handle_readonly(h, index=None, driver=None):
    """Read-only per-UUID telemetry snapshot for one NVML device handle."""
    memory = _safe_nvml(n.nvmlDeviceGetMemoryInfo, h)
    watts = _safe_nvml(n.nvmlDeviceGetPowerUsage, h)
    power_limit = _safe_nvml(n.nvmlDeviceGetPowerManagementLimit, h)
    usage = _safe_nvml(n.nvmlDeviceGetUtilizationRates, h)
    pstate = _safe_nvml(n.nvmlDeviceGetPerformanceState, h)
    pcie_cur_gen = _safe_nvml(n.nvmlDeviceGetCurrPcieLinkGeneration, h)
    pcie_max_gen = _safe_nvml(n.nvmlDeviceGetMaxPcieLinkGeneration, h)
    pcie_cur_w = _safe_nvml(n.nvmlDeviceGetCurrPcieLinkWidth, h)
    pcie_max_w = _safe_nvml(n.nvmlDeviceGetMaxPcieLinkWidth, h)
    pcie_tx = _safe_nvml(n.nvmlDeviceGetPcieThroughput, h, getattr(n, "NVML_PCIE_UTIL_TX_BYTES", 0))
    pcie_rx = _safe_nvml(n.nvmlDeviceGetPcieThroughput, h, getattr(n, "NVML_PCIE_UTIL_RX_BYTES", 1))
    pcie_replays = _safe_nvml(n.nvmlDeviceGetPcieReplayCounter, h)
    pci = _safe_nvml(n.nvmlDeviceGetPciInfo, h)
    procs_raw = _safe_nvml(n.nvmlDeviceGetComputeRunningProcesses, h)
    compute_procs = []
    if isinstance(procs_raw, (list, tuple)):
        for proc in procs_raw[:64]:
            pid = getattr(proc, "pid", None)
            used = getattr(proc, "usedGpuMemory", None)
            if isinstance(pid, int) and pid > 0:
                compute_procs.append({
                    "pid": pid,
                    "vram_bytes": int(used) if isinstance(used, int) and used >= 0 else None,
                })
    vram_used = getattr(memory, "used", None)
    vram_free = getattr(memory, "free", None)
    vram_total = getattr(memory, "total", None)
    if vram_free is None and isinstance(vram_total, int) and isinstance(vram_used, int):
        vram_free = max(0, vram_total - vram_used)
    fan_count = _safe_nvml(n.nvmlDeviceGetNumFans, h)
    fans = []
    if type(fan_count) is int and 0 <= fan_count <= 16:
        for fi in range(fan_count):
            fans.append({
                "index": fi,
                "duty": _safe_nvml(n.nvmlDeviceGetFanSpeed_v2, h, fi),
                "target_duty": _safe_nvml(n.nvmlDeviceGetTargetFanSpeed, h, fi),
                "policy": _safe_nvml(n.nvmlDeviceGetFanControlPolicy_v2, h, fi),
            })
    tx_ok = isinstance(pcie_tx, (int, float)) and not isinstance(pcie_tx, bool)
    rx_ok = isinstance(pcie_rx, (int, float)) and not isinstance(pcie_rx, bool)
    rep_ok = isinstance(pcie_replays, int) and not isinstance(pcie_replays, bool)
    bus_id = getattr(pci, "busId", None)
    if isinstance(bus_id, bytes):
        bus_id = bus_id.decode("utf-8", "replace")
    pci_dev_raw = getattr(pci, "pciDeviceId", None)
    pci_sub_raw = getattr(pci, "pciSubSystemId", None)
    pci_vendor_id = f"{pci_dev_raw & 0xFFFF:04X}" if isinstance(pci_dev_raw, int) and pci_dev_raw > 0 else "10DE"
    pci_device_id = f"{(pci_dev_raw >> 16) & 0xFFFF:04X}" if isinstance(pci_dev_raw, int) and pci_dev_raw > 0 else None
    pci_subsystem_id = f"{pci_sub_raw:08X}" if isinstance(pci_sub_raw, int) and pci_sub_raw > 0 else None
    dev_uuid = _safe_nvml(n.nvmlDeviceGetUUID, h)
    return {
        "available": True,
        "detected": True,
        "inventory_only": False,
        "tunable": True,
        "vendor": "NVIDIA",
        "adapter_type": "discrete",
        "backend": "nvml",
        "sampled_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "index": index,
        "nvml_index": index,
        "id": dev_uuid or f"nvml:{index}",
        "uuid": dev_uuid,
        "name": _safe_nvml(n.nvmlDeviceGetName, h),
        "driver": driver if driver is not None else _safe_nvml(n.nvmlSystemGetDriverVersion),
        "pci_bus_id": bus_id,
        "pci_vendor_id": pci_vendor_id,
        "pci_device_id": pci_device_id,
        "pci_subsystem_id": pci_subsystem_id,
        "temperature_c": _safe_nvml(n.nvmlDeviceGetTemperature, h, n.NVML_TEMPERATURE_GPU),
        "utilization_percent": getattr(usage, "gpu", None),
        "core_clock_mhz": _safe_nvml(n.nvmlDeviceGetClockInfo, h, n.NVML_CLOCK_GRAPHICS),
        "memory_clock_mhz": _safe_nvml(n.nvmlDeviceGetClockInfo, h, n.NVML_CLOCK_MEM),
        "power_w": watts / 1000 if isinstance(watts, (int, float)) else None,
        "power_limit_w": power_limit / 1000 if isinstance(power_limit, (int, float)) else None,
        "vram_used_bytes": vram_used,
        "vram_free_bytes": vram_free,
        "vram_total_bytes": vram_total,
        "vram_used_mib": round(vram_used / 1048576, 1) if isinstance(vram_used, (int, float)) else None,
        "vram_free_mib": round(vram_free / 1048576, 1) if isinstance(vram_free, (int, float)) else None,
        "vram_total_mib": round(vram_total / 1048576, 1) if isinstance(vram_total, (int, float)) else None,
        "pstate": ("P" + str(pstate)) if pstate is not None else None,
        "pcie_current_gen": pcie_cur_gen if isinstance(pcie_cur_gen, int) else None,
        "pcie_max_gen": pcie_max_gen if isinstance(pcie_max_gen, int) else None,
        "pcie_current_width": pcie_cur_w if isinstance(pcie_cur_w, int) else None,
        "pcie_max_width": pcie_max_w if isinstance(pcie_max_w, int) else None,
        "pcie_tx_kbs": int(pcie_tx) if tx_ok else None,
        "pcie_rx_kbs": int(pcie_rx) if rx_ok else None,
        "pcie_throughput_status": "available" if (tx_ok or rx_ok) else "unavailable",
        "pcie_replays": int(pcie_replays) if rep_ok else None,
        "pcie_replays_status": "available" if rep_ok else "unavailable",
        "fans": {"values": fans},
        "fan_percent": next((f["duty"] for f in fans if f["duty"] is not None), None),
        "compute_processes": compute_procs,
        "model_residency": [],
        "expert_distribution": {"status": "unavailable"},
        "kv_allocation": {"status": "unavailable"},
        "source": "NVIDIA NVML read-only multi-UUID query",
    }


def probe_all_gpus(include_other=False, wmi_adapters=None):
    """Simultaneous read-only NVML probe for EVERY detected GPU indexed by hardware UUID.

    When include_other=True (or wmi_adapters is provided), deduplicates and appends
    non-NVIDIA / Windows display adapters via Win32_VideoController.
    """
    sampled_at = dt.datetime.now(dt.timezone.utc).isoformat()
    nv_gpus = []
    nv_reason = None
    try:
        n.nvmlInit()
    except Exception as exc:
        nv_reason = f"NVML unavailable: {type(exc).__name__}"
    else:
        try:
            driver = _safe_nvml(n.nvmlSystemGetDriverVersion)
            count = n.nvmlDeviceGetCount()
            for i in range(min(int(count), 32)):
                try:
                    h = n.nvmlDeviceGetHandleByIndex(i)
                except n.NVMLError:
                    continue
                nv_gpus.append(_probe_handle_readonly(h, index=i, driver=driver))
        finally:
            try:
                n.nvmlShutdown()
            except Exception:
                pass

    if include_other or wmi_adapters is not None:
        from telemetry import merge_gpu_inventories, query_windows_display_adapters
        others = wmi_adapters if wmi_adapters is not None else query_windows_display_adapters()
        gpus = merge_gpu_inventories(nv_gpus, others, sampled_at=sampled_at)
    else:
        gpus = nv_gpus

    by_uuid = {g["uuid"]: g for g in gpus if g.get("uuid")}
    nv_count = sum(1 for g in gpus if not g.get("inventory_only"))
    other_count = len(gpus) - nv_count
    if not nv_gpus:
        return {
            "available": False,
            "detected_any": bool(gpus),
            "sampled_at": sampled_at,
            "device_count": len(gpus),
            "nvidia_count": 0,
            "other_count": other_count,
            "gpus": gpus,
            "by_uuid": by_uuid,
            "reason": nv_reason or "No NVIDIA GPUs detected",
        }
    return {
        "available": True,
        "detected_any": True,
        "sampled_at": sampled_at,
        "device_count": len(gpus),
        "nvidia_count": nv_count,
        "other_count": other_count,
        "gpus": gpus,
        "by_uuid": by_uuid,
        "source": "NVIDIA NVML read-only multi-UUID query",
    }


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
        power_limit = optional(n.nvmlDeviceGetPowerManagementLimit)
        pcie_tx = optional(n.nvmlDeviceGetPcieThroughput, getattr(n, "NVML_PCIE_UTIL_TX_BYTES", 0))
        pcie_rx = optional(n.nvmlDeviceGetPcieThroughput, getattr(n, "NVML_PCIE_UTIL_RX_BYTES", 1))
        pcie_replays = optional(n.nvmlDeviceGetPcieReplayCounter)
        tx_ok = isinstance(pcie_tx, (int, float)) and not isinstance(pcie_tx, bool)
        rx_ok = isinstance(pcie_rx, (int, float)) and not isinstance(pcie_rx, bool)
        rep_ok = isinstance(pcie_replays, int) and not isinstance(pcie_replays, bool)
        vram_free = getattr(memory, "free", None)
        if vram_free is None and isinstance(memory.total, int) and isinstance(memory.used, int):
            vram_free = max(0, memory.total - memory.used)
        value = {"available": True, "sampled_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                 "uuid": self.uuid, "name": n.nvmlDeviceGetName(h), "driver": n.nvmlSystemGetDriverVersion(),
                 "temperature_c": n.nvmlDeviceGetTemperature(h, n.NVML_TEMPERATURE_GPU),
                 "utilization_percent": getattr(optional(n.nvmlDeviceGetUtilizationRates), "gpu", None),
                 "core_clock_mhz": optional(n.nvmlDeviceGetClockInfo, n.NVML_CLOCK_GRAPHICS),
                 "memory_clock_mhz": optional(n.nvmlDeviceGetClockInfo, n.NVML_CLOCK_MEM),
                 "power_w": watts/1000 if watts is not None else None,
                 "power_limit_w": power_limit/1000 if power_limit is not None else None,
                 "elevated": bool(ctypes.windll.shell32.IsUserAnAdmin()) if os.name == "nt" else False,
                 "vram_used_bytes": memory.used, "vram_free_bytes": vram_free, "vram_total_bytes": memory.total,
                 "pcie_current_gen": optional(n.nvmlDeviceGetCurrPcieLinkGeneration),
                 "pcie_max_gen": optional(n.nvmlDeviceGetMaxPcieLinkGeneration),
                 "pcie_current_width": optional(n.nvmlDeviceGetCurrPcieLinkWidth),
                 "pcie_max_width": optional(n.nvmlDeviceGetMaxPcieLinkWidth),
                 "pcie_tx_kbs": int(pcie_tx) if tx_ok else None,
                 "pcie_rx_kbs": int(pcie_rx) if rx_ok else None,
                 "pcie_throughput_status": "available" if (tx_ok or rx_ok) else "unavailable",
                 "pcie_replays": int(pcie_replays) if rep_ok else None,
                 "pcie_replays_status": "available" if rep_ok else "unavailable",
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
