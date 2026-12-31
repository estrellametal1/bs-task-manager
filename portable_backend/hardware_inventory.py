"""Read-only, source-qualified hardware inventory. No SPD bus access or hardware setters.

Runs bounded probes on the existing slow system-inventory worker, never in an
HTTP request or the 1 Hz counter loop. RSMB bytes and unique serials never leave
the collector. The published inventory contains only explicitly selected fields.
"""
from __future__ import annotations

import ctypes
import datetime as dt
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import time
from portable_subprocess import run_external

SCHEMA = "deus-task-manager/hardware-inventory/v2"
INTERVAL_SECONDS = 300
MAX_AGE_SECONDS = 360
MAX_FIRMWARE_BYTES = 4 * 1024 * 1024
MAX_OUTPUT_BYTES = 256 * 1024
MAX_RECORDS = 128
RSMB_SOURCE = "Windows GetSystemFirmwareTable RSMB / SMBIOS Type 16, 17"
CIM_SOURCE = "Windows CIM / Win32_Processor, Win32_BaseBoard, Win32_BIOS, Win32_VideoController"
NVML_SOURCE = "NVIDIA NVML read-only device queries"
CIM_FIELDS = {
    "cpu": ("Name", "Manufacturer", "Description", "SocketDesignation", "NumberOfCores",
            "NumberOfLogicalProcessors", "L2CacheSize", "L3CacheSize", "MaxClockSpeed"),
    "baseboard": ("Manufacturer", "Product", "Version"),
    "bios": ("Manufacturer", "SMBIOSBIOSVersion", "SMBIOSMajorVersion", "SMBIOSMinorVersion"),
    "display_adapters": (
        "Name", "AdapterCompatibility", "DriverVersion", "VideoProcessor",
        "PNPDeviceID", "AdapterRAM", "Status",
        "CurrentHorizontalResolution", "CurrentVerticalResolution", "CurrentRefreshRate",
    ),
}
CIM_CLASSES = {"cpu": "Win32_Processor", "baseboard": "Win32_BaseBoard",
               "bios": "Win32_BIOS", "display_adapters": "Win32_VideoController"}
CIM_NUMERIC = {"NumberOfCores", "NumberOfLogicalProcessors", "L2CacheSize",
               "L3CacheSize", "MaxClockSpeed", "SMBIOSMajorVersion", "SMBIOSMinorVersion",
               "AdapterRAM", "CurrentHorizontalResolution", "CurrentVerticalResolution",
               "CurrentRefreshRate"}
MEMORY_TYPES = {0x12: "DDR", 0x13: "DDR2", 0x18: "DDR3", 0x1A: "DDR4",
                0x1B: "LPDDR", 0x1C: "LPDDR2", 0x1D: "LPDDR3", 0x1E: "LPDDR4",
                0x22: "DDR5", 0x23: "LPDDR5"}
FORM_FACTORS = {0x05: "Chip", 0x09: "DIMM", 0x0B: "Row of chips", 0x0D: "SODIMM", 0x10: "Die"}
SUBSYSTEM_VENDORS = {0x1043: "ASUSTeK", 0x1458: "Gigabyte", 0x1462: "MSI", 0x10DE: "NVIDIA",
                     0x19DA: "ZOTAC", 0x3842: "EVGA"}
GPU_FIELDS = ("index", "uuid", "name", "architecture", "driver", "vbios", "board_part_number",
              "pci_bus_id", "pci_device_vendor_id", "pci_subsystem_id", "subsystem_vendor_id",
              "subsystem_vendor", "framebuffer_total_bytes", "memory_bus_width_bits",
              "cuda_compute_capability", "reported_gpu_cores", "max_graphics_clock_mhz",
              "max_memory_clock_mhz", "pcie_current_generation", "pcie_current_width",
              "pcie_max_generation", "pcie_max_width", "factory_power_limit_w")
GPU_TEXT = {"uuid", "name", "architecture", "driver", "vbios", "board_part_number",
            "pci_bus_id", "pci_device_vendor_id", "pci_subsystem_id", "subsystem_vendor_id",
            "subsystem_vendor", "cuda_compute_capability"}


def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def clean_text(value):
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    if not isinstance(value, str):
        return None
    value = "".join(c for c in value if c.isprintable()).strip()[:256]
    return value or None


def number(value, minimum=0, maximum=2**63-1):
    if type(value) not in (int, float) or not minimum <= value <= maximum or not math.isfinite(value):
        return None
    return value


def source_result(source, status, data=None, reason=None, **extra):
    return {"source": source, "status": status, "sampled_at": stamp(),
            "data": data, "reason": reason, **extra}


def unavailable(source, reason="Provider unavailable"):
    return source_result(source, "UNAVAILABLE", reason=reason)


def read_firmware():
    if os.name != "nt":
        raise OSError("Windows firmware API required")
    fn = ctypes.WinDLL("kernel32", use_last_error=True).GetSystemFirmwareTable
    fn.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
    fn.restype = ctypes.c_uint32
    sig = int.from_bytes(b"RSMB", "big")
    size = fn(sig, 0, None, 0)
    if not 8 <= size <= MAX_FIRMWARE_BYTES:
        raise OSError("Firmware table size unavailable")
    buf = ctypes.create_string_buffer(size)
    got = fn(sig, 0, buf, size)
    if got != size:
        raise OSError("Firmware table changed during read")
    return buf.raw


def parse_memory_table(raw):
    """Decode only permitted Type 16/17 fields from a RawSMBIOSData buffer."""
    if not isinstance(raw, (bytes, bytearray)) or not 8 <= len(raw) <= MAX_FIRMWARE_BYTES:
        raise ValueError("Invalid firmware buffer size")
    _, major, minor, revision, size = struct.unpack_from("<BBBBI", raw)
    if size != len(raw) - 8:
        raise ValueError("SMBIOS length mismatch")
    table = raw[8:]
    arrays, modules, handles = [], [], set()
    pos, count, ended = 0, 0, False
    while pos < len(table):
        count += 1
        if count > 4096 or pos + 4 > len(table):
            raise ValueError("SMBIOS record bounds")
        kind, length, handle = struct.unpack_from("<BBH", table, pos)
        end = pos + length
        if length < 4 or end > len(table):
            raise ValueError("SMBIOS formatted length")
        tail = table.find(b"\x00\x00", end)
        if tail < end:
            raise ValueError("SMBIOS unterminated string area")
        rec = table[pos:end]
        strings = table[end:tail].split(b"\x00") if tail > end else []
        pos = tail + 2
        if kind == 127:
            ended = True
            break
        if kind not in (16, 17):
            continue
        if handle in handles or len(arrays)+len(modules) >= MAX_RECORDS:
            raise ValueError("Duplicate or excessive memory records")
        handles.add(handle)

        def u(off, n=1):
            return int.from_bytes(rec[off:off+n], "little") if off+n <= len(rec) else None

        def st(off):
            idx = u(off)
            return clean_text(strings[idx-1]) if idx and idx <= len(strings) else None

        if kind == 16:
            if length < 0x0F:
                raise ValueError("Short Type 16")
            # Type 16 location/use/error-correction and reported number of devices.
            cap = u(0x07, 4)
            max_bytes = u(0x0F, 8) if cap == 0x80000000 else cap*1024 if cap else None
            arrays.append({"handle": handle, "use_code": u(0x05),
                           "error_correction_code": u(0x06),
                           "reported_slots": u(0x0D, 2),
                           "maximum_capacity_bytes": max_bytes})
            continue
        if length < 0x15:
            raise ValueError("Short Type 17")
        capacity = u(0x0C, 2)
        if capacity == 0:
            occupancy, capacity_bytes = "EMPTY", 0
        elif capacity == 0xFFFF:
            occupancy, capacity_bytes = "UNKNOWN", None
        elif capacity == 0x7FFF:
            ext = u(0x1C, 4)
            capacity_bytes = (ext & 0x7FFFFFFF)*1048576 if ext and not ext & 0x80000000 else None
            occupancy = "POPULATED" if capacity_bytes else "UNKNOWN"
        else:
            capacity_bytes = (capacity & 0x7FFF)*(1024 if capacity & 0x8000 else 1048576)
            occupancy = "POPULATED" if capacity_bytes else "UNKNOWN"

        def speed(off, ext):
            v = u(off, 2)
            if v == 0xFFFF:
                v = u(ext, 4) if (major, minor) >= (3, 3) else None
                if v and v & 0x80000000:
                    return None
            return v if v else None

        def width(off):
            v = u(off, 2)
            return v if v not in (None, 0, 0xFFFF) else None

        ranks = (u(0x1B) or 0) & 0x0F
        mem_type = u(0x12)
        form = u(0x0E)
        occupied = occupancy == "POPULATED"
        # Per-slot data is firmware inventory, not raw SPD, actual measured clock,
        # channel topology or a memory stability assessment. Never expose offsets
        # 18h/19h (serial and asset tags).
        modules.append({
            "slot_id": "SMBIOS-17-%04X" % handle,
            "array_handle": u(0x04, 2),
            "device_locator": st(0x10), "bank_locator": st(0x11),
            "occupancy": occupancy, "capacity_bytes": capacity_bytes,
            "manufacturer": st(0x17) if occupied else None,
            "part_number": st(0x1A) if occupied else None,
            "memory_type_code": mem_type if occupied else None,
            "memory_type": MEMORY_TYPES.get(mem_type) if occupied else None,
            "form_factor_code": form if occupied else None,
            "form_factor": FORM_FACTORS.get(form) if occupied else None,
            "data_width_bits": width(0x0A) if occupied else None,
            "total_width_bits": width(0x08) if occupied else None,
            "ranks_reported": ranks or None if occupied else None,
            "rated_speed_raw": speed(0x15, 0x54) if occupied else None,
            "configured_speed_raw": speed(0x20, 0x58) if occupied else None,
            "speed_unit": "MT/s" if (major, minor) >= (3, 1) else "firmware-reported (legacy units)",
            "configured_voltage_mv": (u(0x26, 2) or None) if occupied else None,
            "minimum_voltage_mv": (u(0x22, 2) or None) if occupied else None,
            "maximum_voltage_mv": (u(0x24, 2) or None) if occupied else None,
        })
    if not ended:
        raise ValueError("No SMBIOS end-of-table marker")
    # Memory Array Use 03h = system memory. Do not count video/cache arrays as RAM.
    system_handles = {a["handle"] for a in arrays if a["use_code"] == 3}
    if not system_handles:
        raise ValueError("System memory array not identified")
    system_arrays = [a for a in arrays if a["handle"] in system_handles]
    system_modules = [m for m in modules if m["array_handle"] in system_handles]
    return {
        "smbios_version": "%d.%d" % (major, minor), "dmi_revision": revision,
        "arrays": system_arrays, "slots": system_modules,
        "reported_slots": sum(a["reported_slots"] for a in system_arrays),
        "populated_slots": sum(m["occupancy"] == "POPULATED" for m in system_modules),
        "empty_slots": sum(m["occupancy"] == "EMPTY" for m in system_modules),
        "unknown_slots": sum(m["occupancy"] == "UNKNOWN" for m in system_modules),
        "known_populated_capacity_bytes": sum(m["capacity_bytes"] for m in system_modules
                                               if m["occupancy"] == "POPULATED"),
        "raw_spd_available": False, "timings_available": False,
    }


def read_memory():
    try:
        data = parse_memory_table(read_firmware())
        return source_result(RSMB_SOURCE, "READY" if data["slots"] else "PARTIAL", data,
                             None if data["slots"] else "No system memory device records")
    except (OSError, ValueError, struct.error):
        return unavailable(RSMB_SOURCE, "Firmware table unavailable or invalid; no slot data inferred")


def bounded_json(args, timeout):
    """Fixed local commands only; no shell and no user-controlled arguments."""
    runner = subprocess.run if args[:1] == [sys.executable] else run_external
    result = runner(args, cwd=str(Path(__file__).resolve().parent),
                            capture_output=True, timeout=timeout, check=False,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            env={**os.environ, "PYTHONIOENCODING": "utf-8",
                                 "PYTHONDONTWRITEBYTECODE": "1"})
    if result.returncode != 0 or len(result.stdout) > MAX_OUTPUT_BYTES:
        raise ValueError("Probe failed or output exceeded bound")
    return json.loads(result.stdout.decode("utf-8-sig"))


def cim_script():
    lines = ["$ErrorActionPreference='Stop'",
             "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)",
             "$out=[ordered]@{}"]
    for group, klass in CIM_CLASSES.items():
        fields = ",".join(CIM_FIELDS[group])
        lines.append("try{$out['"+group+"']=[ordered]@{status='READY';data=@(Get-CimInstance -ClassName "+
                     klass+" -OperationTimeoutSec 3 | Select-Object -Property "+fields+
                     " -First "+str(MAX_RECORDS)+")}}catch{$out['"+group+
                     "']=[ordered]@{status='UNAVAILABLE';data=@()}}")
    lines.append("$out|ConvertTo-Json -Depth 5 -Compress")
    return "\n".join(lines)


def sanitize_cim(raw):
    result = {}
    for group, fields in CIM_FIELDS.items():
        value = raw.get(group) if isinstance(raw, dict) else None
        if not isinstance(value, dict) or value.get("status") != "READY" or not isinstance(value.get("data"), list):
            result[group] = {"status": "UNAVAILABLE", "data": []}
            continue
        data = [{key: number(row.get(key)) if key in CIM_NUMERIC else clean_text(row.get(key))
                 for key in fields}
                for row in value["data"][:MAX_RECORDS] if isinstance(row, dict)]
        result[group] = {"status": "READY" if data else "UNAVAILABLE", "data": data}
    return result


def read_cim():
    if os.name != "nt":
        return unavailable(CIM_SOURCE, "Windows CIM required")
    try:
        exe = str(Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
        raw = bounded_json([exe, "-NoProfile", "-NonInteractive", "-Command", cim_script()], 20)
        data = sanitize_cim(raw)
        ready = sum(v["status"] == "READY" for v in data.values())
        return source_result(CIM_SOURCE, "READY" if ready == len(data) else "PARTIAL" if ready else "UNAVAILABLE",
                             data, None if ready == len(data) else "One or more CIM classes unavailable")
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return unavailable(CIM_SOURCE, "CIM query failed or timed out")


def collect_nvml_child():
    """Isolated read-only child. Never import GPUControl or use NVML setters."""
    import pynvml as n
    def optional(fn):
        try:
            return fn()
        except (n.NVMLError, AttributeError, TypeError, ValueError):
            return None

    n.nvmlInit()
    try:
        driver = optional(n.nvmlSystemGetDriverVersion)
        arch = {getattr(n, key): key.removeprefix("NVML_DEVICE_ARCH_")
                for key in dir(n) if key.startswith("NVML_DEVICE_ARCH_")
                and isinstance(getattr(n, key), int)}
        count = n.nvmlDeviceGetCount()
        rows = []
        for i in range(min(count, 32)):
            h = optional(lambda: n.nvmlDeviceGetHandleByIndex(i))
            if h is None:
                rows.append({"index": i, "name": None})
                continue
            pci = optional(lambda: n.nvmlDeviceGetPciInfo(h))
            device_id = number(getattr(pci, "pciDeviceId", None), 1, 0xFFFFFFFF)
            subsystem = number(getattr(pci, "pciSubSystemId", None), 1, 0xFFFFFFFF)
            vendor = subsystem & 0xFFFF if type(subsystem) is int else None
            cap = optional(lambda: n.nvmlDeviceGetCudaComputeCapability(h))
            arch_value = optional(lambda: n.nvmlDeviceGetArchitecture(h))
            power = optional(lambda: n.nvmlDeviceGetPowerManagementDefaultLimit(h))
            rows.append({
                "index": i, "uuid": optional(lambda: n.nvmlDeviceGetUUID(h)),
                "name": optional(lambda: n.nvmlDeviceGetName(h)),
                "driver": driver, "architecture": arch.get(arch_value),
                "vbios": optional(lambda: n.nvmlDeviceGetVbiosVersion(h)),
                "board_part_number": optional(lambda: n.nvmlDeviceGetBoardPartNumber(h)),
                "pci_bus_id": getattr(pci, "busId", None),
                "pci_device_vendor_id": "%08X" % device_id if device_id else None,
                "pci_subsystem_id": "%08X" % subsystem if subsystem else None,
                "subsystem_vendor_id": "%04X" % vendor if vendor else None,
                "subsystem_vendor": SUBSYSTEM_VENDORS.get(vendor),
                "framebuffer_total_bytes": optional(lambda: n.nvmlDeviceGetMemoryInfo(h).total),
                "memory_bus_width_bits": optional(lambda: n.nvmlDeviceGetMemoryBusWidth(h)),
                "cuda_compute_capability": ".".join(map(str, cap)) if cap else None,
                "reported_gpu_cores": optional(lambda: n.nvmlDeviceGetNumGpuCores(h)),
                "max_graphics_clock_mhz": optional(lambda: n.nvmlDeviceGetMaxClockInfo(h, n.NVML_CLOCK_GRAPHICS)),
                "max_memory_clock_mhz": optional(lambda: n.nvmlDeviceGetMaxClockInfo(h, n.NVML_CLOCK_MEM)),
                "pcie_current_generation": optional(lambda: n.nvmlDeviceGetCurrPcieLinkGeneration(h)),
                "pcie_current_width": optional(lambda: n.nvmlDeviceGetCurrPcieLinkWidth(h)),
                "pcie_max_generation": optional(lambda: n.nvmlDeviceGetMaxPcieLinkGeneration(h)),
                "pcie_max_width": optional(lambda: n.nvmlDeviceGetMaxPcieLinkWidth(h)),
                "factory_power_limit_w": power/1000 if power is not None else None,
            })
        return sanitize_gpu({"device_count": count, "devices": rows})
    finally:
        n.nvmlShutdown()


def sanitize_gpu(raw):
    if not isinstance(raw, dict) or not isinstance(raw.get("devices"), list):
        raise ValueError("Invalid GPU inventory")
    rows = []
    for r in raw["devices"][:32]:
        if not isinstance(r, dict):
            continue
        rows.append({key: clean_text(r.get(key)) if key in GPU_TEXT else number(r.get(key))
                     for key in GPU_FIELDS})
    uuids = [r["uuid"] for r in rows if r.get("uuid")]
    return {"device_count": number(raw.get("device_count"), 0, 256), "devices": rows,
            "inventory_only": True, "continuous_device_uuids": uuids,
            "primary_device_uuid": uuids[0] if uuids else None}


def read_nvml():
    try:
        command = [sys.executable, "--internal-nvml-probe"] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__).resolve()), "--nvml"]
        data = sanitize_gpu(bounded_json(command, 10))
        status = "READY" if data["devices"] and all(d["name"] for d in data["devices"]) else "PARTIAL"
        if not data["devices"]:
            status = "UNAVAILABLE"
        return source_result(NVML_SOURCE, status, data, None if status == "READY" else "No complete NVIDIA device inventory")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return unavailable(NVML_SOURCE, "NVML inventory failed, unsupported or timed out")


def collect(stop=None):
    start = time.monotonic()
    # Keep independent sources so one failure does not suppress the others.
    providers = {}
    for key, source, reader in (("memory", RSMB_SOURCE, read_memory), ("cim", CIM_SOURCE, read_cim),
                                ("gpu", NVML_SOURCE, read_nvml)):
        if stop is not None and stop.is_set():
            break
        try:
            providers[key] = reader()
        except Exception:
            providers[key] = unavailable(source, "Provider failed; no values inferred")
    states = [p["status"] for p in providers.values()]
    status = "READY" if all(s == "READY" for s in states) else "PARTIAL" if any(s in ("READY", "PARTIAL") for s in states) else "UNAVAILABLE"
    all_gpus = build_unified_gpu_inventory(providers.get("gpu"), providers.get("cim"))
    return {"schema": SCHEMA, "sampled_at": stamp(), "status": status,
            "refresh_seconds": INTERVAL_SECONDS, "max_age_seconds": MAX_AGE_SECONDS,
            "collection_seconds": round(time.monotonic()-start, 3),
            "providers": providers, "gpus": all_gpus, "raw_spd_available": False,
            "serials_and_asset_tags_excluded": True}


def build_unified_gpu_inventory(gpu_provider, cim_provider):
    """Deduplicated inventory combining NVML NVIDIA GPUs + non-NVIDIA Win32_VideoController adapters."""
    from telemetry import _classify_adapter_type, _infer_vendor, _parse_pnp_ids, merge_gpu_inventories
    nv_rows = []
    if isinstance(gpu_provider, dict) and isinstance((gpu_provider.get("data") or {}).get("devices"), list):
        for idx, d in enumerate(gpu_provider["data"]["devices"]):
            if not isinstance(d, dict):
                continue
            dev_ven = d.get("pci_device_vendor_id")
            pci_ven = dev_ven[4:8].upper() if isinstance(dev_ven, str) and len(dev_ven) == 8 else "10DE"
            pci_dev = dev_ven[0:4].upper() if isinstance(dev_ven, str) and len(dev_ven) == 8 else None
            nv_rows.append({
                "available": True,
                "index": d.get("index", idx),
                "uuid": d.get("uuid"),
                "name": d.get("name"),
                "vendor": "NVIDIA",
                "driver": d.get("driver"),
                "pci_bus_id": d.get("pci_bus_id"),
                "pci_vendor_id": pci_ven,
                "pci_device_id": pci_dev,
                "pci_subsystem_id": d.get("pci_subsystem_id"),
                "vram_total_bytes": d.get("framebuffer_total_bytes"),
                "pcie_current_gen": d.get("pcie_current_generation"),
                "pcie_current_width": d.get("pcie_current_width"),
                "pcie_max_gen": d.get("pcie_max_generation"),
                "pcie_max_width": d.get("pcie_max_width"),
                "architecture": d.get("architecture"),
                "subsystem_vendor": d.get("subsystem_vendor"),
                "vbios": d.get("vbios"),
                "cuda_compute_capability": d.get("cuda_compute_capability"),
                "factory_power_limit_w": d.get("factory_power_limit_w"),
                "source": NVML_SOURCE,
            })
    wmi_rows = []
    adapters = (((cim_provider or {}).get("data") or {}).get("display_adapters") or {}).get("data")
    if isinstance(adapters, list):
        for a in adapters:
            if not isinstance(a, dict) or not a.get("Name"):
                continue
            pnp = a.get("PNPDeviceID")
            ven_id, dev_id, sub_id = _parse_pnp_ids(pnp)
            vendor = _infer_vendor(a.get("AdapterCompatibility"), ven_id, a["Name"])
            ram = a.get("AdapterRAM")
            h_res, v_res, hz = a.get("CurrentHorizontalResolution"), a.get("CurrentVerticalResolution"), a.get("CurrentRefreshRate")
            res = f"{int(h_res)}x{int(v_res)}" + (f" @ {int(hz)} Hz" if hz else "") if (h_res and v_res) else None
            wmi_rows.append({
                "name": a["Name"],
                "vendor": vendor,
                "adapter_compatibility": a.get("AdapterCompatibility"),
                "pnp_device_id": pnp,
                "pci_vendor_id": ven_id,
                "pci_device_id": dev_id,
                "pci_subsystem_id": sub_id,
                "adapter_ram_bytes": int(ram) if isinstance(ram, (int, float)) and ram > 0 else None,
                "driver": a.get("DriverVersion"),
                "windows_status": a.get("Status"),
                "video_processor": a.get("VideoProcessor"),
                "display_resolution": res,
                "adapter_type": _classify_adapter_type(a["Name"], vendor, pnp),
            })
    return merge_gpu_inventories(nv_rows, wmi_rows)


class InventoryCache:
    """One writer: SystemMetrics.slow_loop. No additional thread or timer."""
    def __init__(self, collector=collect, monotonic=time.monotonic):
        self.collector, self.monotonic = collector, monotonic
        self.next_due = 0
        self.value = {"schema": SCHEMA, "sampled_at": None, "status": "COLLECTING",
                      "refresh_seconds": INTERVAL_SECONDS, "max_age_seconds": MAX_AGE_SECONDS,
                      "providers": {}, "raw_spd_available": False,
                      "serials_and_asset_tags_excluded": True}

    def refresh_if_due(self):
        if self.monotonic() < self.next_due:
            return self.value
        try:
            self.value = self.collector()
        except Exception:
            # Do not reuse previous inventory as fresh or expose exception paths.
            self.value = {**self.value, "status": "UNAVAILABLE", "sampled_at": stamp(),
                          "providers": {}, "reason": "Inventory collection failed"}
        self.next_due = self.monotonic()+INTERVAL_SECONDS
        return self.value


if __name__ == "__main__":
    if sys.argv[1:] == ["--nvml"]:
        print(json.dumps(collect_nvml_child(), ensure_ascii=True, allow_nan=False))
    elif sys.argv[1:] == ["--probe"]:
        print(json.dumps(collect(), ensure_ascii=True, allow_nan=False))
    else:
        raise SystemExit("Use --probe or internal --nvml")
