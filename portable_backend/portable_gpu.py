"""Optional read-only NVML telemetry. Never invokes hardware setters."""
import collections
import math
import time
from telemetry import (
    CachedDisplayAdapters,
    Telemetry,
    merge_gpu_inventories,
    query_cpu_sensors,
    query_windows_display_adapters,
    stamp,
)
from gpu_sensor_extension import read_extended_gpu

def optional(fn):
    try:
        value = fn()
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value
    except Exception:
        return None

def _read_single_handle(n, h, index, driver, sampled_at):
    memory = optional(lambda: n.nvmlDeviceGetMemoryInfo(h))
    usage = optional(lambda: n.nvmlDeviceGetUtilizationRates(h))
    power = optional(lambda: n.nvmlDeviceGetPowerUsage(h))
    power_limit = optional(lambda: n.nvmlDeviceGetPowerManagementLimit(h))
    state = optional(lambda: n.nvmlDeviceGetPerformanceState(h))
    fan_count = optional(lambda: n.nvmlDeviceGetNumFans(h))
    fans = []
    if type(fan_count) is int and 0 <= fan_count <= 16:
        for i in range(fan_count):
            fans.append({"index": i, "duty": optional(lambda i=i: n.nvmlDeviceGetFanSpeed_v2(h, i)),
                         "policy": optional(lambda i=i: n.nvmlDeviceGetFanControlPolicy_v2(h, i)),
                         "target_duty": optional(lambda i=i: n.nvmlDeviceGetTargetFanSpeed(h, i))})
    pci = optional(lambda: n.nvmlDeviceGetPciInfo(h))
    bus_id = getattr(pci, "busId", None)
    if isinstance(bus_id, bytes):
        bus_id = bus_id.decode("utf-8", "replace")
    pci_dev_raw = getattr(pci, "pciDeviceId", None)
    pci_sub_raw = getattr(pci, "pciSubSystemId", None)
    pci_vendor_id = f"{pci_dev_raw & 0xFFFF:04X}" if isinstance(pci_dev_raw, int) and pci_dev_raw > 0 else "10DE"
    pci_device_id = f"{(pci_dev_raw >> 16) & 0xFFFF:04X}" if isinstance(pci_dev_raw, int) and pci_dev_raw > 0 else None
    pci_subsystem_id = f"{pci_sub_raw:08X}" if isinstance(pci_sub_raw, int) and pci_sub_raw > 0 else None
    pcie_cur_gen = optional(lambda: n.nvmlDeviceGetCurrPcieLinkGeneration(h))
    pcie_max_gen = optional(lambda: n.nvmlDeviceGetMaxPcieLinkGeneration(h))
    pcie_cur_w = optional(lambda: n.nvmlDeviceGetCurrPcieLinkWidth(h))
    pcie_max_w = optional(lambda: n.nvmlDeviceGetMaxPcieLinkWidth(h))
    pcie_tx = optional(lambda: n.nvmlDeviceGetPcieThroughput(h, getattr(n, "NVML_PCIE_UTIL_TX_BYTES", 0)))
    pcie_rx = optional(lambda: n.nvmlDeviceGetPcieThroughput(h, getattr(n, "NVML_PCIE_UTIL_RX_BYTES", 1)))
    pcie_replays = optional(lambda: n.nvmlDeviceGetPcieReplayCounter(h))
    tx_ok = isinstance(pcie_tx, (int, float)) and not isinstance(pcie_tx, bool)
    rx_ok = isinstance(pcie_rx, (int, float)) and not isinstance(pcie_rx, bool)
    rep_ok = isinstance(pcie_replays, int) and not isinstance(pcie_replays, bool)
    vram_used = getattr(memory, "used", None)
    vram_free = getattr(memory, "free", None)
    vram_total = getattr(memory, "total", None)
    if vram_free is None and isinstance(vram_total, int) and isinstance(vram_used, int):
        vram_free = max(0, vram_total - vram_used)
    procs_raw = optional(lambda: n.nvmlDeviceGetComputeRunningProcesses(h))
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
    dev_uuid = optional(lambda: n.nvmlDeviceGetUUID(h))
    return {
        "available": True, "detected": True, "inventory_only": False, "tunable": True,
        "vendor": "NVIDIA", "adapter_type": "discrete", "backend": "nvml",
        "status": "READY", "sampled_at": sampled_at, "index": index, "nvml_index": index,
        "id": dev_uuid or f"nvml:{index}",
        "uuid": dev_uuid,
        "name": optional(lambda: n.nvmlDeviceGetName(h)),
        "driver": driver,
        "pci_bus_id": bus_id,
        "pci_vendor_id": pci_vendor_id,
        "pci_device_id": pci_device_id,
        "pci_subsystem_id": pci_subsystem_id,
        "source": "NVIDIA NVML read-only multi-UUID queries",
        "temperature_c": optional(lambda: n.nvmlDeviceGetTemperature(h, n.NVML_TEMPERATURE_GPU)),
        "utilization_percent": getattr(usage, "gpu", None),
        "vram_used_bytes": vram_used,
        "vram_free_bytes": vram_free,
        "vram_total_bytes": vram_total,
        "vram_used_mib": round(vram_used / 1048576, 1) if isinstance(vram_used, (int, float)) else None,
        "vram_free_mib": round(vram_free / 1048576, 1) if isinstance(vram_free, (int, float)) else None,
        "vram_total_mib": round(vram_total / 1048576, 1) if isinstance(vram_total, (int, float)) else None,
        "core_clock_mhz": optional(lambda: n.nvmlDeviceGetClockInfo(h, n.NVML_CLOCK_GRAPHICS)),
        "memory_clock_mhz": optional(lambda: n.nvmlDeviceGetClockInfo(h, n.NVML_CLOCK_MEM)),
        "power_w": power / 1000 if power is not None else None,
        "power_limit_w": power_limit / 1000 if power_limit is not None else None,
        "pstate": "P" + str(state) if state is not None else None,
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
        "extended_sensors": read_extended_gpu(h, n),
    }


def read_all_gpus(include_other=True, wmi_adapters=None):
    """Simultaneous read-only NVML poll for ALL NVIDIA GPUs plus non-NVIDIA WMI adapters."""
    sampled_at = stamp()
    nv_gpus = []
    nv_reason = None
    try:
        import pynvml as n
        n.nvmlInit()
    except Exception:
        nv_reason = "A readable NVIDIA driver is not available on this computer."
    else:
        try:
            count = n.nvmlDeviceGetCount()
            if not count:
                nv_reason = "No NVIDIA devices detected."
            else:
                driver = optional(n.nvmlSystemGetDriverVersion)
                for idx in range(min(int(count), 32)):
                    h = optional(lambda idx=idx: n.nvmlDeviceGetHandleByIndex(idx))
                    if h is None:
                        continue
                    nv_gpus.append(_read_single_handle(n, h, idx, driver, sampled_at))
                if not nv_gpus:
                    nv_reason = "No readable NVIDIA devices."
        except Exception:
            nv_reason = "NVIDIA telemetry is unavailable or unsupported."
        finally:
            try:
                n.nvmlShutdown()
            except Exception:
                pass

    other_rows = wmi_adapters if wmi_adapters is not None else (query_windows_display_adapters() if include_other else [])
    all_gpus = merge_gpu_inventories(nv_gpus, other_rows, sampled_at=sampled_at)
    by_uuid = {g["uuid"]: g for g in all_gpus if g.get("uuid")}
    nv_count = sum(1 for g in all_gpus if not g.get("inventory_only"))
    other_count = len(all_gpus) - nv_count
    if not nv_gpus:
        return {
            "available": False, "detected_any": bool(all_gpus),
            "status": "INVENTORY_ONLY" if all_gpus else "UNAVAILABLE",
            "sampled_at": sampled_at, "device_count": len(all_gpus),
            "nvidia_count": 0, "other_count": other_count,
            "gpus": all_gpus, "by_uuid": by_uuid,
            "reason": nv_reason or "NVIDIA telemetry is unavailable or unsupported.",
        }
    return {
        "available": True, "detected_any": True, "status": "READY", "sampled_at": sampled_at,
        "device_count": len(all_gpus), "nvidia_count": nv_count, "other_count": other_count,
        "gpus": all_gpus, "by_uuid": by_uuid,
        "source": "NVIDIA NVML read-only multi-UUID queries",
    }


def read_gpu(include_other=True, wmi_adapters=None):
    multi = read_all_gpus(include_other=include_other, wmi_adapters=wmi_adapters)
    if not multi.get("available") or not multi.get("gpus"):
        return {
            "available": False,
            "detected_any": bool(multi.get("gpus")),
            "status": multi.get("status", "UNAVAILABLE"),
            "sampled_at": multi.get("sampled_at", stamp()),
            "reason": multi.get("reason", "NVIDIA telemetry is unavailable or unsupported."),
            "device_count": multi.get("device_count", 0),
            "nvidia_count": multi.get("nvidia_count", 0),
            "other_count": multi.get("other_count", 0),
            "gpus": multi.get("gpus", []),
            "by_uuid": multi.get("by_uuid", {}),
        }
    primary = dict(multi["gpus"][0])
    primary["device_count"] = multi["device_count"]
    primary["nvidia_count"] = multi["nvidia_count"]
    primary["other_count"] = multi["other_count"]
    primary["gpus"] = multi["gpus"]
    primary["by_uuid"] = multi["by_uuid"]
    return primary

def read_cpu():
    # An optional local data feed. Only read the known packet and verify
    # the sampler. The normal portable build continues to use WMI.
    import os
    from pathlib import Path
    directory = os.environ.get("BS_TM_CPU_SENSOR_DIR")
    if directory and Path(directory).is_absolute() and not directory.startswith(("/", chr(92))):
        from sensor_bridge import read_snapshot
        return read_snapshot(Path(directory) / "state" / "status.json")
    packet = query_cpu_sensors()
    rows = packet.get("sensors", [])
    cpu_rows = [r for r in rows if any(kind in str(r.get("identifier", "")).lower()
                                      for kind in ("intelcpu", "amdcpu"))]
    def measured(row, kind):
        value = row.get("value")
        return row.get("type") == kind and type(value) in (int, float) and math.isfinite(value)
    packages = [r["value"] for r in cpu_rows if measured(r, "Temperature")
                and "package" in str(r.get("name", "")).lower() and 0 < r["value"] < 150]
    cores = [r["value"] for r in cpu_rows if measured(r, "Temperature")
             and "core" in str(r.get("name", "")).lower()
             and "max" not in str(r.get("name", "")).lower()
             and "average" not in str(r.get("name", "")).lower() and 0 < r["value"] < 150]
    powers = [r["value"] for r in cpu_rows if measured(r, "Power")
              and "package" in str(r.get("name", "")).lower() and 0 <= r["value"] < 2000]
    package = max(packages) if packages else None
    available = package is not None or bool(cores)
    return {**packet, "available": available, "status": "READY" if available else "UNAVAILABLE",
            "sampled_at": packet.get("sampled_at") or stamp(),
            "source": "Existing LibreHardwareMonitor / OpenHardwareMonitor WMI provider",
            "cpu_temperature_c": package, "package_temp_c": package,
            "core_max_temp_c": max(cores) if cores else None,
            "core_average_temp_c": sum(cores) / len(cores) if cores else None,
            "package_power_w": max(powers) if powers else None,
            "reason": None if available else "No qualified CPU thermal provider is available; no driver is installed automatically."}

class PortableTelemetry(Telemetry):
    def __init__(self, config):
        super().__init__(config)
        self.gpu_history = collections.deque(maxlen=config["history_points"])
        self._wmi_adapters = CachedDisplayAdapters(ttl_seconds=45.0)

    def slow_loop(self):
        last_gpu = last_sensor = -1e20
        while not self.stop.is_set():
            now = time.monotonic()
            if now - last_gpu >= self.config["gpu_poll_seconds"]:
                try:
                    gpu = read_gpu(include_other=True, wmi_adapters=self._wmi_adapters.get())
                except Exception:
                    gpu = {"available": False, "status": "ERROR", "sampled_at": stamp(),
                           "gpus": [], "by_uuid": {}, "device_count": 0,
                           "reason": "GPU provider failed; later samples will retry."}
                with self.lock:
                    self.current["gpu"] = gpu
                    self.current["gpus"] = list(gpu.get("gpus") or [])
                    self.gpu_history.append(dict(gpu))
                last_gpu = time.monotonic()
            if self.stop.is_set():
                break
            if now - last_sensor >= self.config["sensor_poll_seconds"]:
                try:
                    sensors = read_cpu()
                except Exception:
                    sensors = {"available": False, "status": "ERROR", "sampled_at": stamp(), "sensors": [],
                               "reason": "CPU sensor provider failed; later samples will retry."}
                with self.lock:
                    self.current["cpu_sensors"] = sensors
                last_sensor = time.monotonic()
            self.stop.wait(.1)
