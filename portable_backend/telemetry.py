"""Bounded passive telemetry. No hardware settings, solver imports or writes."""
from __future__ import annotations

import collections
import csv
import datetime as dt
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import importlib.util
import hashlib
from pathlib import Path

import psutil
from portable_subprocess import run_external

PCI_PNP_RE = re.compile(
    r"PCI\\VEN_([0-9A-F]{4})&DEV_([0-9A-F]{4})(?:&SUBSYS_([0-9A-F]{8}))?",
    re.IGNORECASE,
)
PCI_VENDOR_NAMES = {
    "10DE": "NVIDIA",
    "8086": "Intel",
    "1002": "AMD",
    "1022": "AMD",
    "1414": "Microsoft",
    "1AF4": "VirtIO",
    "15AD": "VMware",
    "80EE": "VirtualBox",
}
VIRTUAL_ADAPTER_HINTS = (
    "virtual", "basic display", "remote", "meta ", "parsec", "citrix",
    "indirect", "idd", "mirror", "spacedesk", "luminon", "rdp", "vnc",
    "teamviewer", "splashtop", "headless", "dummy",
)
INTEGRATED_ADAPTER_HINTS = (
    "uhd graphics", "hd graphics", "iris", "xe graphics", "intel(r) graphics",
    "radeon(tm) graphics", "radeon graphics", "vega", "apu",
)
WMI_VIDEO_SCRIPT = (
    "$ErrorActionPreference='Stop';"
    "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
    "$rows=@(Get-CimInstance -ClassName Win32_VideoController -OperationTimeoutSec 3 | "
    "Select-Object -First 32 Name,AdapterCompatibility,PNPDeviceID,AdapterRAM,"
    "DriverVersion,Status,VideoProcessor,CurrentHorizontalResolution,"
    "CurrentVerticalResolution,CurrentRefreshRate);"
    "ConvertTo-Json -InputObject $rows -Depth 3 -Compress"
)


def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def cpu_percent(previous, current):
    """Windows system includes kernel work; do not add DPC/interrupt twice."""
    if previous is None:
        return {"active": None, "user": None, "kernel": None}
    user = max(0.0, current.user - previous.user)
    kernel = max(0.0, current.system - previous.system)
    idle = max(0.0, current.idle - previous.idle)
    total = user + kernel + idle
    if total <= 0:
        return {"active": None, "user": None, "kernel": None}
    return {"active": 100 * (user + kernel) / total,
            "user": 100 * user / total, "kernel": 100 * kernel / total}


def _clean_gpu_text(value, limit=256):
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    if not isinstance(value, str):
        return None
    cleaned = "".join(c for c in value if c.isprintable()).strip()[:limit]
    return cleaned or None


def _normalize_pci_bus(value):
    text = _clean_gpu_text(value, 64)
    if not text:
        return None
    m = re.fullmatch(r"([0-9a-fA-F]{4,8}):([0-9a-fA-F]{2}):([0-9a-fA-F]{2})\.([0-7])", text)
    if not m:
        return None
    a, b, c, d = (int(x, 16) for x in m.groups())
    return "%08X:%02X:%02X.%X" % (a, b, c, d)


def _normalize_adapter_name(value):
    text = _clean_gpu_text(value, 256)
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).lower()


def _parse_pnp_ids(pnp_id):
    text = _clean_gpu_text(pnp_id, 256)
    if not text:
        return None, None, None
    m = PCI_PNP_RE.search(text)
    if not m:
        return None, None, None
    ven, dev, sub = m.groups()
    return ven.upper(), dev.upper(), (sub.upper() if sub else None)


def _infer_vendor(adapter_compat, pci_vendor_id, name):
    if pci_vendor_id and pci_vendor_id.upper() in PCI_VENDOR_NAMES:
        return PCI_VENDOR_NAMES[pci_vendor_id.upper()]
    compat = _clean_gpu_text(adapter_compat, 128)
    if compat:
        low = compat.lower()
        if "nvidia" in low:
            return "NVIDIA"
        if "intel" in low:
            return "Intel"
        if "advanced micro" in low or low == "amd" or "ati " in low:
            return "AMD"
        if "microsoft" in low:
            return "Microsoft"
        return compat
    n_low = (name or "").lower()
    if "nvidia" in n_low or "geforce" in n_low or "quadro" in n_low:
        return "NVIDIA"
    if "intel" in n_low:
        return "Intel"
    if "amd" in n_low or "radeon" in n_low:
        return "AMD"
    if "microsoft" in n_low:
        return "Microsoft"
    return "Other"


def _classify_adapter_type(name, vendor, pnp_id):
    n_low = (name or "").lower()
    p_up = (pnp_id or "").upper()
    if p_up.startswith(("ROOT\\", "SWD\\", "USB\\")) or any(h in n_low for h in VIRTUAL_ADAPTER_HINTS):
        return "virtual"
    if vendor == "Intel" and "arc" not in n_low and any(h in n_low for h in INTEGRATED_ADAPTER_HINTS):
        return "integrated"
    if vendor == "AMD" and any(h in n_low for h in ("radeon(tm) graphics", "radeon graphics")) and "rx " not in n_low and "pro " not in n_low:
        return "integrated"
    if p_up.startswith("PCI\\"):
        return "discrete"
    return "other"


def _metrics_status_for(gpu):
    has_live = bool(gpu.get("available"))
    return {
        "temperature": "available" if has_live and gpu.get("temperature_c") is not None else "unavailable",
        "utilization": "available" if has_live and gpu.get("utilization_percent") is not None else "unavailable",
        "vram_live": "available" if has_live and gpu.get("vram_used_bytes") is not None else "unavailable",
        "power": "available" if has_live and gpu.get("power_w") is not None else "unavailable",
        "clocks": "available" if has_live and gpu.get("core_clock_mhz") is not None else "unavailable",
        "fans": "available" if has_live and (gpu.get("fan_percent") is not None or bool((gpu.get("fans") or {}).get("values"))) else "unavailable",
        "pcie": "available" if has_live and gpu.get("pcie_current_gen") is not None else "unavailable",
    }


def query_windows_display_adapters():
    """Read-only Windows Win32_VideoController enumeration for non-NVIDIA / other GPUs."""
    if os.name != "nt":
        return []
    executable = shutil.which("powershell.exe")
    if not executable:
        sys_root = os.environ.get("SystemRoot")
        if sys_root:
            cand = Path(sys_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            if cand.is_file():
                executable = str(cand)
    if not executable:
        return []
    try:
        result = run_external(
            [executable, "-NoProfile", "-NonInteractive", "-Command", WMI_VIDEO_SCRIPT],
            capture_output=True, text=True, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode != 0 or not (result.stdout or "").strip():
            return []
        raw = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out = []
    for row in raw[:32]:
        if not isinstance(row, dict):
            continue
        name = _clean_gpu_text(row.get("Name"), 160)
        if not name:
            continue
        pnp_id = _clean_gpu_text(row.get("PNPDeviceID"), 256)
        ven_id, dev_id, sub_id = _parse_pnp_ids(pnp_id)
        compat = _clean_gpu_text(row.get("AdapterCompatibility"), 128)
        vendor = _infer_vendor(compat, ven_id, name)
        ram_raw = number(row.get("AdapterRAM"))
        ram_bytes = int(ram_raw) if ram_raw is not None and ram_raw > 0 else None
        h_res = number(row.get("CurrentHorizontalResolution"))
        v_res = number(row.get("CurrentVerticalResolution"))
        hz = number(row.get("CurrentRefreshRate"))
        resolution = None
        if h_res and v_res:
            resolution = f"{int(h_res)}x{int(v_res)}" + (f" @ {int(hz)} Hz" if hz else "")
        out.append({
            "name": name,
            "vendor": vendor,
            "adapter_compatibility": compat,
            "pnp_device_id": pnp_id,
            "pci_vendor_id": ven_id,
            "pci_device_id": dev_id,
            "pci_subsystem_id": sub_id,
            "adapter_ram_bytes": ram_bytes,
            "driver": _clean_gpu_text(row.get("DriverVersion"), 64),
            "windows_status": _clean_gpu_text(row.get("Status"), 32),
            "video_processor": _clean_gpu_text(row.get("VideoProcessor"), 128),
            "display_resolution": resolution,
            "adapter_type": _classify_adapter_type(name, vendor, pnp_id),
        })
    return out


class CachedDisplayAdapters:
    """Thread-safe TTL cache for Win32_VideoController so 2s GPU polling never spams WMI."""

    def __init__(self, ttl_seconds=45.0, reader=None):
        self.ttl_seconds = float(ttl_seconds)
        self.reader = reader or query_windows_display_adapters
        self._lock = threading.Lock()
        self._cached = []
        self._next_due = 0.0

    def get(self, force=False):
        now = time.monotonic()
        with self._lock:
            if not force and now < self._next_due:
                return [dict(item) for item in self._cached]
        try:
            fresh = list(self.reader() or [])
        except Exception:
            fresh = []
        with self._lock:
            if fresh or self._next_due == 0.0:
                self._cached = [dict(item) for item in fresh]
            self._next_due = time.monotonic() + self.ttl_seconds
            return [dict(item) for item in self._cached]


def _names_match_nvidia(nv_name, wmi_name):
    a = _normalize_adapter_name(nv_name)
    b = _normalize_adapter_name(wmi_name)
    if not a or not b:
        return False
    if a == b:
        return True
    a_short = a.removeprefix("nvidia ").removeprefix("geforce ").strip()
    b_short = b.removeprefix("nvidia ").removeprefix("geforce ").strip()
    return bool(a_short and b_short and (a_short == b_short or a_short in b or b_short in a))


def merge_gpu_inventories(nvml_gpus, wmi_adapters, sampled_at=None):
    """Merge ALL NVML/NVIDIA GPUs with deduplicated Windows Win32_VideoController adapters.

    Matching is strictly 1-to-1 per NVML card (PCI bus -> PCI ven/dev/subsys ->
    PCI ven/dev -> normalized adapter name) so identical dual NVIDIA cards are
    never collapsed and NVIDIA GPUs are never double-counted, while Intel/AMD/
    Microsoft/virtual display adapters appear cleanly with honest unavailable tags.
    """
    ts = sampled_at or stamp()
    merged = []
    for pos, raw in enumerate(nvml_gpus or []):
        if not isinstance(raw, dict):
            continue
        g = dict(raw)
        g.setdefault("sampled_at", ts)
        g["nvml_index"] = g.get("nvml_index") if g.get("nvml_index") is not None else g.get("index", pos)
        g["index"] = pos
        g["id"] = g.get("uuid") or g.get("id") or f"nvml:{g['nvml_index']}"
        g.setdefault("vendor", "NVIDIA")
        g.setdefault("adapter_type", "discrete")
        g.setdefault("backend", "nvml" if "nvml" in str(g.get("source") or "").lower() else "nvidia-smi")
        g["detected"] = True
        g["inventory_only"] = False
        g.setdefault("tunable", True)
        g["metrics_status"] = _metrics_status_for(g)
        merged.append(g)

    claimed_nv = set()

    def _find_match(wmi):
        w_bus = _normalize_pci_bus(wmi.get("pci_bus_id"))
        w_ven = (wmi.get("pci_vendor_id") or "").upper() or None
        w_dev = (wmi.get("pci_device_id") or "").upper() or None
        w_sub = (wmi.get("pci_subsystem_id") or "").upper() or None
        w_name = wmi.get("name") or ""
        w_vendor = wmi.get("vendor") or ""

        # Pass 1: exact PCI bus match
        if w_bus:
            for idx, g in enumerate(merged):
                if idx not in claimed_nv and _normalize_pci_bus(g.get("pci_bus_id")) == w_bus:
                    return idx
        # Pass 2: exact PCI vendor + device + subsystem ID (1-to-1)
        if w_ven and w_dev and w_sub:
            for idx, g in enumerate(merged):
                if idx in claimed_nv:
                    continue
                if ((g.get("pci_vendor_id") or "").upper() == w_ven
                        and (g.get("pci_device_id") or "").upper() == w_dev
                        and (g.get("pci_subsystem_id") or "").upper() == w_sub):
                    return idx
        # Pass 3: exact PCI vendor + device ID (1-to-1)
        if w_ven and w_dev:
            for idx, g in enumerate(merged):
                if idx in claimed_nv:
                    continue
                if ((g.get("pci_vendor_id") or "").upper() == w_ven
                        and (g.get("pci_device_id") or "").upper() == w_dev):
                    return idx
        # Pass 4: NVIDIA vendor + normalized adapter name match (1-to-1; handles nvidia-smi CSV fallback)
        if w_ven == "10DE" or w_vendor.upper() == "NVIDIA":
            for idx, g in enumerate(merged):
                if idx not in claimed_nv and _names_match_nvidia(g.get("name"), w_name):
                    return idx
        return None

    seen_other_ids = set()
    for wmi in (wmi_adapters or []):
        if not isinstance(wmi, dict) or not wmi.get("name"):
            continue
        match_idx = _find_match(wmi)
        if match_idx is not None:
            claimed_nv.add(match_idx)
            target = merged[match_idx]
            if wmi.get("pnp_device_id") and not target.get("pnp_device_id"):
                target["pnp_device_id"] = wmi["pnp_device_id"]
            if wmi.get("driver") and not target.get("windows_driver_version"):
                target["windows_driver_version"] = wmi["driver"]
            if wmi.get("windows_status"):
                target["windows_status"] = wmi["windows_status"]
            if wmi.get("video_processor") and not target.get("video_processor"):
                target["video_processor"] = wmi["video_processor"]
            if wmi.get("adapter_ram_bytes") is not None:
                target["adapter_ram_bytes"] = wmi["adapter_ram_bytes"]
            if wmi.get("display_resolution"):
                target["display_resolution"] = wmi["display_resolution"]
            if wmi.get("pci_vendor_id") and not target.get("pci_vendor_id"):
                target["pci_vendor_id"] = wmi["pci_vendor_id"]
            if wmi.get("pci_device_id") and not target.get("pci_device_id"):
                target["pci_device_id"] = wmi["pci_device_id"]
            if wmi.get("pci_subsystem_id") and not target.get("pci_subsystem_id"):
                target["pci_subsystem_id"] = wmi["pci_subsystem_id"]
            continue

        pnp = wmi.get("pnp_device_id")
        base_id = f"wmi:{pnp}" if pnp else f"wmi:{_normalize_adapter_name(wmi['name'])}"
        other_id = base_id
        suffix = 2
        while other_id in seen_other_ids:
            other_id = f"{base_id}#{suffix}"
            suffix += 1
        seen_other_ids.add(other_id)

        ram_bytes = wmi.get("adapter_ram_bytes")
        vram_mib = round(ram_bytes / 1048576.0, 1) if isinstance(ram_bytes, int) and ram_bytes > 0 else None
        ram_note = (
            "Windows WMI AdapterRAM (32-bit capped at ~4 GiB)"
            if isinstance(ram_bytes, int) and ram_bytes >= 4293918720
            else "Windows WMI AdapterRAM" if isinstance(ram_bytes, int) and ram_bytes > 0
            else "unavailable"
        )
        other = {
            "available": False,
            "detected": True,
            "inventory_only": True,
            "tunable": False,
            "status": "INVENTORY_ONLY",
            "sampled_at": ts,
            "index": len(merged),
            "nvml_index": None,
            "id": other_id,
            "uuid": None,
            "name": wmi["name"],
            "vendor": wmi.get("vendor") or _infer_vendor(wmi.get("adapter_compatibility"), wmi.get("pci_vendor_id"), wmi["name"]),
            "adapter_type": wmi.get("adapter_type") or _classify_adapter_type(wmi["name"], wmi.get("vendor"), pnp),
            "backend": "wmi",
            "driver": wmi.get("driver"),
            "windows_driver_version": wmi.get("driver"),
            "windows_status": wmi.get("windows_status") or "Unknown",
            "pnp_device_id": pnp,
            "pci_bus_id": _normalize_pci_bus(wmi.get("pci_bus_id")),
            "pci_vendor_id": wmi.get("pci_vendor_id"),
            "pci_device_id": wmi.get("pci_device_id"),
            "pci_subsystem_id": wmi.get("pci_subsystem_id"),
            "video_processor": wmi.get("video_processor"),
            "display_resolution": wmi.get("display_resolution"),
            "adapter_ram_bytes": ram_bytes,
            "vram_note": ram_note,
            "temperature_c": None,
            "utilization_percent": None,
            "core_clock_mhz": None,
            "memory_clock_mhz": None,
            "vram_used_mib": None,
            "vram_free_mib": None,
            "vram_total_mib": vram_mib,
            "vram_used_bytes": None,
            "vram_free_bytes": None,
            "vram_total_bytes": ram_bytes,
            "power_w": None,
            "power_limit_w": None,
            "pcie_current_gen": None,
            "pcie_max_gen": None,
            "pcie_current_width": None,
            "pcie_max_width": None,
            "pcie_rx_kbs": None,
            "pcie_tx_kbs": None,
            "pcie_throughput_status": "unavailable",
            "pcie_replays": None,
            "pcie_replays_status": "unavailable",
            "fan_percent": None,
            "fans": {"values": []},
            "pstate": None,
            "model_residency": [],
            "expert_distribution": {"status": "unavailable"},
            "kv_allocation": {"status": "unavailable"},
            "reason": "Non-NVIDIA / Windows display adapter (NVML live telemetry unavailable)",
            "source": "Windows Win32_VideoController (read-only)",
        }
        other["metrics_status"] = _metrics_status_for(other)
        merged.append(other)

    for idx, g in enumerate(merged):
        g["index"] = idx
    return merged


def _parse_gpu_row(row, sampled_at):
    """Parse one nvidia-smi CSV row (16-col multi-UUID or legacy 8-col)."""
    if len(row) >= 16:
        idx = number(row[0])
        mem_used = number(row[5])
        mem_free = number(row[6])
        mem_total = number(row[7])
        return {
            "available": True,
            "sampled_at": sampled_at,
            "index": int(idx) if idx is not None else None,
            "uuid": row[1] or None,
            "name": row[2],
            "temperature_c": number(row[3]),
            "utilization_percent": number(row[4]),
            "vram_used_mib": mem_used,
            "vram_free_mib": mem_free,
            "vram_total_mib": mem_total,
            "vram_used_bytes": int(round(mem_used * 1048576)) if mem_used is not None else None,
            "vram_free_bytes": int(round(mem_free * 1048576)) if mem_free is not None else None,
            "vram_total_bytes": int(round(mem_total * 1048576)) if mem_total is not None else None,
            "power_w": number(row[8]),
            "power_limit_w": number(row[9]),
            "pcie_current_gen": int(number(row[10])) if number(row[10]) is not None else None,
            "pcie_max_gen": int(number(row[11])) if number(row[11]) is not None else None,
            "pcie_current_width": int(number(row[12])) if number(row[12]) is not None else None,
            "pcie_max_width": int(number(row[13])) if number(row[13]) is not None else None,
            "pcie_rx_kbs": None,
            "pcie_tx_kbs": None,
            "pcie_throughput_status": "unavailable",
            "pcie_replays": None,
            "pcie_replays_status": "unavailable",
            "fan_percent": number(row[14]),
            "pstate": row[15] or None,
            "model_residency": [],
            "expert_distribution": {"status": "unavailable"},
            "kv_allocation": {"status": "unavailable"},
            "source": "nvidia-smi read-only multi-UUID query",
        }
    if len(row) == 8:
        mem_used = number(row[3])
        mem_total = number(row[4])
        mem_free = max(0.0, mem_total - mem_used) if (mem_used is not None and mem_total is not None) else None
        return {
            "available": True,
            "sampled_at": sampled_at,
            "index": 0,
            "uuid": None,
            "name": row[0],
            "temperature_c": number(row[1]),
            "utilization_percent": number(row[2]),
            "vram_used_mib": mem_used,
            "vram_free_mib": mem_free,
            "vram_total_mib": mem_total,
            "vram_used_bytes": int(round(mem_used * 1048576)) if mem_used is not None else None,
            "vram_free_bytes": int(round(mem_free * 1048576)) if mem_free is not None else None,
            "vram_total_bytes": int(round(mem_total * 1048576)) if mem_total is not None else None,
            "power_w": number(row[5]),
            "power_limit_w": None,
            "pcie_current_gen": None,
            "pcie_max_gen": None,
            "pcie_current_width": None,
            "pcie_max_width": None,
            "pcie_rx_kbs": None,
            "pcie_tx_kbs": None,
            "pcie_throughput_status": "unavailable",
            "pcie_replays": None,
            "pcie_replays_status": "unavailable",
            "fan_percent": number(row[6]),
            "pstate": row[7] or None,
            "model_residency": [],
            "expert_distribution": {"status": "unavailable"},
            "kv_allocation": {"status": "unavailable"},
            "source": "nvidia-smi read-only query",
        }
    return None


def query_gpus(include_other=True, wmi_adapters=None):
    """Simultaneous per-UUID read-only telemetry for ALL NVIDIA GPUs plus non-NVIDIA WMI adapters."""
    sampled_at = stamp()
    nv_gpus = []
    nv_reason = None
    executable = shutil.which("nvidia-smi")
    if not executable:
        nv_reason = "nvidia-smi is not installed"
    else:
        fields = (
            "index,uuid,name,temperature.gpu,utilization.gpu,"
            "memory.used,memory.free,memory.total,"
            "power.draw,power.limit,"
            "pcie.link.gen.current,pcie.link.gen.max,"
            "pcie.link.width.current,pcie.link.width.max,"
            "fan.speed,pstate"
        )
        command = [executable, f"--query-gpu={fields}", "--format=csv,noheader,nounits"]
        try:
            result = run_external(command, capture_output=True, text=True, timeout=3,
                                  creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            if result.returncode:
                nv_reason = "NVIDIA telemetry query failed"
            else:
                for raw_row in csv.reader(result.stdout.splitlines()):
                    if not raw_row:
                        continue
                    parsed = _parse_gpu_row([x.strip() for x in raw_row], sampled_at)
                    if parsed is not None:
                        nv_gpus.append(parsed)
                if not nv_gpus:
                    nv_reason = "Unexpected NVIDIA telemetry format"
        except (OSError, subprocess.TimeoutExpired):
            nv_reason = "NVIDIA telemetry unavailable or query timed out"

    other_rows = wmi_adapters if wmi_adapters is not None else (query_windows_display_adapters() if include_other else [])
    all_gpus = merge_gpu_inventories(nv_gpus, other_rows, sampled_at=sampled_at)
    by_uuid = {g["uuid"]: g for g in all_gpus if g.get("uuid")}
    nv_count = sum(1 for g in all_gpus if not g.get("inventory_only"))
    other_count = len(all_gpus) - nv_count
    if not nv_gpus:
        return {
            "available": False,
            "detected_any": bool(all_gpus),
            "sampled_at": sampled_at,
            "device_count": len(all_gpus),
            "nvidia_count": 0,
            "other_count": other_count,
            "gpus": all_gpus,
            "by_uuid": by_uuid,
            "reason": nv_reason or "NVIDIA telemetry unavailable",
        }
    return {
        "available": True,
        "detected_any": True,
        "sampled_at": sampled_at,
        "device_count": len(all_gpus),
        "nvidia_count": nv_count,
        "other_count": other_count,
        "gpus": all_gpus,
        "by_uuid": by_uuid,
        "source": all_gpus[0]["source"],
    }


def query_gpu(include_other=True, wmi_adapters=None):
    """Backwards-compatible primary GPU snapshot enriched with all detected GPUs (NVIDIA + other)."""
    multi = query_gpus(include_other=include_other, wmi_adapters=wmi_adapters)
    if not multi.get("available") or not multi.get("gpus"):
        return {
            "available": False,
            "detected_any": bool(multi.get("gpus")),
            "sampled_at": multi.get("sampled_at") or stamp(),
            "device_count": multi.get("device_count", 0),
            "nvidia_count": multi.get("nvidia_count", 0),
            "other_count": multi.get("other_count", 0),
            "gpus": multi.get("gpus", []),
            "by_uuid": multi.get("by_uuid", {}),
            "reason": multi.get("reason", "NVIDIA telemetry unavailable"),
        }
    primary = dict(multi["gpus"][0])
    primary["device_count"] = multi["device_count"]
    primary["nvidia_count"] = multi["nvidia_count"]
    primary["other_count"] = multi["other_count"]
    primary["gpus"] = multi["gpus"]
    primary["by_uuid"] = multi["by_uuid"]
    return primary


def per_cpu_percent(previous, current):
    # A topology/count change invalidates the counter interval, not the science.
    aligned = previous is not None and len(previous) == len(current)
    return [cpu_percent(previous[i] if aligned else None, value)
            for i, value in enumerate(current)]


def history_sample(sample):
    gpu = sample["gpu"]
    gpus_list = sample.get("gpus") if isinstance(sample.get("gpus"), list) else (gpu.get("gpus") if isinstance(gpu.get("gpus"), list) else [])
    per_gpu = []
    for idx, g in enumerate(gpus_list[:16]):
        if not isinstance(g, dict) or not g.get("available"):
            continue
        vram_pct = (100 * g["vram_used_bytes"] / g["vram_total_bytes"]
                    if g.get("vram_total_bytes") and g.get("vram_used_bytes") is not None else None)
        per_gpu.append({
            "index": g.get("index", idx),
            "id": g.get("uuid") or g.get("id") or f"gpu:{idx}",
            "util": g.get("utilization_percent"),
            "vram": vram_pct,
            "temp": g.get("temperature_c"),
        })
    return {"at": sample["sampled_at"], "cpu_active": sample["cpu_active_percent"],
            "cpu_kernel": sample["cpu_kernel_percent"], "logical_cpus": sample["logical_cpus"],
            "ram": sample["ram_percent"], "gpu": gpu.get("utilization_percent"),
            "gpu_temperature": gpu.get("temperature_c"),
            "cpu_temperature": sample["cpu_sensors"].get("cpu_temperature_c"),
            "cpu_core_max": sample["cpu_sensors"].get("core_max_temp_c"),
            "cpu_core_average": sample["cpu_sensors"].get("core_average_temp_c"),
            "vram": 100*gpu["vram_used_bytes"]/gpu["vram_total_bytes"]
                if gpu.get("vram_total_bytes") and gpu.get("vram_used_bytes") is not None else None,
            "gpus": per_gpu}


def query_cpu_sensors(config=None):
    """Use existing readable sensor providers only. ACPI zones are not CPU cores."""
    if config and config.get("cpu_sensor_helper"):
        try:
            source = Path(config["cpu_sensor_helper"])
            if hashlib.sha256(source.read_bytes()).hexdigest() != config["cpu_sensor_helper_sha256"]:
                raise ValueError("CPU bridge source hash changed")
            spec = importlib.util.spec_from_file_location("cec_cpu_sensor_bridge_001", source)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module.read_snapshot()
        except (OSError, ValueError, KeyError):
            return {"available": False, "cpu_temperature_c": None, "sensors": [],
                    "reason": "CPU sensor bridge identity is unverified.", "status": "BRIDGE_UNVERIFIED"}
    if os.name != "nt":
        return {"available": False, "reason": "Windows sensor provider is required", "sensors": []}
    executable = shutil.which("powershell.exe")
    if not executable:
        return {"available": False, "reason": "Sensor reader unavailable", "sensors": []}
    script = """
$out = @()
foreach ($ns in @('root/LibreHardwareMonitor','root/OpenHardwareMonitor')) {
  try {
    $out += @(Get-CimInstance -Namespace $ns -ClassName Sensor -OperationTimeoutSec 2 -ErrorAction Stop |
      Where-Object { $_.SensorType -in @('Temperature','Fan','Power') } |
      ForEach-Object { [pscustomobject]@{name=$_.Name;value=$_.Value;identifier=$_.Identifier;parent=$_.Parent;type=$_.SensorType;source=$ns} })
  } catch {}
}
ConvertTo-Json -InputObject @($out) -Compress
"""
    try:
        result = run_external([executable, "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, timeout=6,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        rows = json.loads(result.stdout or "[]")
        if isinstance(rows, dict):
            rows = [rows]
        cpu = [r for r in rows if r.get("type") == "Temperature" and
               any(x in str(r.get("identifier", "")).lower() for x in ("intelcpu", "amdcpu")) and
               number(r.get("value")) is not None and 0 < number(r.get("value")) < 150]
        return {"available": bool(cpu), "sampled_at": stamp(), "sensors": rows,
                "cpu_temperature_c": max((number(r["value"]) for r in cpu), default=None),
                "reason": None if cpu else "No readable CPU sensor provider. Armoury UI temperatures are not a continuous API."}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {"available": False, "reason": "CPU sensor query unavailable or timed out", "sensors": []}


class Telemetry:
    def __init__(self, config):
        self.config = config
        self.history = collections.deque(maxlen=config["history_points"])
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.current = {"sampled_at": None,
                        "gpu": {"available": False, "gpus": [], "by_uuid": {}, "device_count": 0, "reason": "Collecting first sample"},
                        "gpus": [],
                        "cpu_sensors": {"available": False, "reason": "Collecting first sample", "sensors": []}}
        self._wmi_adapters = CachedDisplayAdapters(ttl_seconds=45.0)
        self.previous = None
        self.previous_processes = {}
        self.process_history = collections.deque(maxlen=config["history_points"])
        self.process_lock = threading.Lock()
        self.identities = []
        self.last_process_sample = -1e20
        self.process_rows = []
        self.thread = threading.Thread(target=self.loop, name="CEC-passive-telemetry", daemon=True)
        self.slow_thread = threading.Thread(target=self.slow_loop, name="CEC-passive-sensors", daemon=True)

    def start(self):
        self.slow_thread.start()
        self.thread.start()

    def set_identities(self, identities):
        with self.lock:
            self.identities = [dict(p) for p in identities]

    def slow_loop(self):
        # Driver/process launch latency must never stall CPU/RAM graphs. One
        # bounded collector, not a new thread/process for every UI request.
        last_gpu = last_sensor = -1e20
        while not self.stop.is_set():
            now = time.monotonic()
            if now-last_gpu >= self.config["gpu_poll_seconds"]:
                gpu = query_gpu(include_other=True, wmi_adapters=self._wmi_adapters.get())
                with self.lock:
                    self.current["gpu"] = gpu
                    self.current["gpus"] = list(gpu.get("gpus") or [])
                last_gpu = time.monotonic()
            if now-last_sensor >= self.config["sensor_poll_seconds"]:
                sensors = query_cpu_sensors(self.config)
                with self.lock:
                    self.current["cpu_sensors"] = sensors
                last_sensor = time.monotonic()
            self.stop.wait(.1)

    def loop(self):
        while not self.stop.is_set():
            started = time.monotonic()
            current = psutil.cpu_times(percpu=True)
            cores = per_cpu_percent(self.previous, current)
            self.previous = current
            active = [c["active"] for c in cores if c["active"] is not None]
            kernel = [c["kernel"] for c in cores if c["kernel"] is not None]
            memory = psutil.virtual_memory()
            sample = {"sampled_at": stamp(), "cpu_active_percent": sum(active)/len(active) if active else None,
                      "cpu_kernel_percent": sum(kernel)/len(kernel) if kernel else None,
                      "logical_cpu_count": len(cores), "logical_cpus": cores,
                      "ram_used_bytes": memory.total-memory.available, "ram_total_bytes": memory.total,
                      "ram_percent": 100*(memory.total-memory.available)/memory.total}
            with self.lock:
                sample["gpu"] = self.current["gpu"]
                sample["gpus"] = list(self.current.get("gpus") or (self.current["gpu"].get("gpus") if isinstance(self.current.get("gpu"), dict) else []) or [])
                sample["cpu_sensors"] = self.current["cpu_sensors"]
                self.current = sample
                self.history.append(history_sample(sample))
                identities = list(self.identities)
            self.process_sample(identities)
            self.stop.wait(max(.01, self.config["telemetry_seconds"]-(time.monotonic()-started)))

    def process_sample(self, identities):
        with self.process_lock:
            return self._process_sample(identities)

    def _process_sample(self, identities):
        now = time.monotonic(); rows = []
        if now-self.last_process_sample < .9*self.config["telemetry_seconds"]:
            return self.process_rows
        self.last_process_sample = now
        live_keys = set()
        for item in identities:
            if not item.get("alive"):
                continue
            try:
                p = psutil.Process(item["pid"])
                if p.create_time() != item["created"]:
                    continue
                times = p.cpu_times(); key = (p.pid, p.create_time()); prior = self.previous_processes.get(key)
                live_keys.add(key)
                user = kernel = None
                if prior and now-prior[0] >= .9*self.config["telemetry_seconds"]:
                    user = max(0, times.user-prior[1])/(now-prior[0])*100
                    kernel = max(0, times.system-prior[2])/(now-prior[0])*100
                self.previous_processes[key] = (now, times.user, times.system)
                rows.append({"pid": p.pid, "user_seconds": times.user, "kernel_seconds": times.system,
                             "user_percent_one_core": user, "kernel_percent_one_core": kernel,
                             "active_percent_one_core": user+kernel if user is not None else None})
            except (psutil.Error, KeyError):
                continue
        self.previous_processes = {key: value for key, value in self.previous_processes.items() if key in live_keys}
        self.process_rows = rows
        valid = [r for r in rows if r["active_percent_one_core"] is not None]
        sample = {"at": stamp(), "active": sum(r["active_percent_one_core"] for r in valid) if valid else None,
                  "kernel": sum(r["kernel_percent_one_core"] for r in valid) if valid else None}
        with self.lock:
            self.process_history.append(sample)
        return rows

    def snapshot(self):
        with self.lock:
            return {**self.current, "history": list(self.history), "cec_history": list(self.process_history),
                    "process_times": list(self.process_rows),
                    "refresh_policy": {"CPU_RAM_process_seconds": self.config["telemetry_seconds"],
                                       "GPU_seconds": self.config["gpu_poll_seconds"],
                                       "CPU_sensor_seconds": self.config["sensor_poll_seconds"],
                                       "science_seconds": 5},
                    "cpu_time_definition": "Active=user+system(kernel). Kernel is a subset, not extra activity. Host percentages are normalized over logical CPUs; CEC percentages are in single-core units.",
                    "thermal_guard": False, "hardware_settings_changed": False}
