"""Optional read-only NVML telemetry. Never invokes hardware setters."""
import collections
import math
import time
from telemetry import Telemetry, query_cpu_sensors, stamp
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

def read_gpu():
    try:
        import pynvml as n
        n.nvmlInit()
    except Exception:
        return {"available": False, "status": "UNAVAILABLE",
                "reason": "A readable NVIDIA driver is not available on this computer.", "sampled_at": stamp()}
    try:
        count = n.nvmlDeviceGetCount()
        if not count:
            raise ValueError("No NVIDIA devices")
        h = n.nvmlDeviceGetHandleByIndex(0)
        memory = optional(lambda: n.nvmlDeviceGetMemoryInfo(h))
        usage = optional(lambda: n.nvmlDeviceGetUtilizationRates(h))
        power = optional(lambda: n.nvmlDeviceGetPowerUsage(h))
        state = optional(lambda: n.nvmlDeviceGetPerformanceState(h))
        fan_count = optional(lambda: n.nvmlDeviceGetNumFans(h))
        fans = []
        if type(fan_count) is int and 0 <= fan_count <= 16:
            for i in range(fan_count):
                fans.append({"index": i, "duty": optional(lambda i=i: n.nvmlDeviceGetFanSpeed_v2(h, i)),
                             "policy": optional(lambda i=i: n.nvmlDeviceGetFanControlPolicy_v2(h, i)),
                             "target_duty": optional(lambda i=i: n.nvmlDeviceGetTargetFanSpeed(h, i))})
        result = {
            "available": True, "status": "READY", "sampled_at": stamp(), "index": 0,
            "name": optional(lambda: n.nvmlDeviceGetName(h)),
            "driver": optional(n.nvmlSystemGetDriverVersion),
            "source": "NVIDIA NVML read-only queries",
            "temperature_c": optional(lambda: n.nvmlDeviceGetTemperature(h, n.NVML_TEMPERATURE_GPU)),
            "utilization_percent": getattr(usage, "gpu", None),
            "vram_used_bytes": getattr(memory, "used", None),
            "vram_total_bytes": getattr(memory, "total", None),
            "core_clock_mhz": optional(lambda: n.nvmlDeviceGetClockInfo(h, n.NVML_CLOCK_GRAPHICS)),
            "memory_clock_mhz": optional(lambda: n.nvmlDeviceGetClockInfo(h, n.NVML_CLOCK_MEM)),
            "power_w": power / 1000 if power is not None else None,
            "pstate": "P" + str(state) if state is not None else None,
            "fans": {"values": fans},
            "fan_percent": next((f["duty"] for f in fans if f["duty"] is not None), None),
            "device_count": count,
            "extended_sensors": read_extended_gpu(h, n),
        }
        return result
    except Exception:
        return {"available": False, "status": "UNAVAILABLE", "sampled_at": stamp(),
                "reason": "NVIDIA telemetry is unavailable or unsupported."}
    finally:
        try:
            n.nvmlShutdown()
        except Exception:
            pass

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

    def slow_loop(self):
        last_gpu = last_sensor = -1e20
        while not self.stop.is_set():
            now = time.monotonic()
            if now - last_gpu >= self.config["gpu_poll_seconds"]:
                try:
                    gpu = read_gpu()
                except Exception:
                    gpu = {"available": False, "status": "ERROR", "sampled_at": stamp(),
                           "reason": "GPU provider failed; later samples will retry."}
                with self.lock:
                    self.current["gpu"] = gpu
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
