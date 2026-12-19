"""Local firmware and DIMM comparison. No firmware or power-plan setters."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time

import psutil
from gpu_broker import atomic


def processor_revision():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            raw = winreg.QueryValueEx(key, "Update Revision")[0]
            if isinstance(raw, bytes):
                return raw.hex()
    except (OSError, ImportError):
        pass
    return None


def recent_events():
    # Fetch counts only. Never persist message bodies, machine names or event XML.
    ps = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    script = r"""
    $ErrorActionPreference='Stop'
    function CountEvents($provider, $id) {
        $filter=@{LogName='System';ProviderName=$provider;StartTime=(Get-Date).AddDays(-7)}
        if($id){$filter.Id=$id}
        try {return @(Get-WinEvent -FilterHashtable $filter -MaxEvents 1000).Count}
        catch {if($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*'){return 0};return $null}
    }
    @{whea=CountEvents 'Microsoft-Windows-WHEA-Logger' $null
      unexpected_restart=CountEvents 'Microsoft-Windows-Kernel-Power' 41} | ConvertTo-Json -Compress
    """
    proc = subprocess.run([str(ps), "-NonInteractive", "-NoProfile", "-Command", script],
                          capture_output=True, check=True, timeout=12,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    return json.loads(proc.stdout)


def summarize(inventory):
    providers = inventory.get("providers") or {}
    memory = providers.get("memory", {}).get("data") or {}
    tables = providers.get("cim", {}).get("data") or {}
    def field(section, key):
        rows = (tables.get(section) or {}).get("data") or []
        return rows[0].get(key) if rows else None
    slots = []
    for row in memory.get("slots", []):
        slots.append({k: row.get(k) for k in ("device_locator", "capacity_bytes", "part_number",
                     "memory_type", "configured_speed_raw", "speed_unit", "configured_voltage_mv")})
    return {"processor": field("cpu", "Name"), "board": field("baseboard", "Product"),
            "bios": field("bios", "SMBIOSBIOSVersion"), "revision_bytes": processor_revision(),
            "slots": slots}


class Review:
    def __init__(self, data_dir):
        self.file = Path(data_dir)/"platform-baseline.json"
        self.lock = threading.Lock()
        self.events = {}
        self.last_refresh = None
        self.boot = int(psutil.boot_time())

    def refresh(self):
        try:
            self.events = recent_events()
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, AttributeError):
            self.events = {}

    def snapshot(self, inventory, save=False):
        with self.lock:
            if self.last_refresh is None or time.monotonic()-self.last_refresh > 300:
                self.last_refresh = time.monotonic()
                threading.Thread(target=self.refresh, daemon=True).start()
            current = summarize(inventory)
            ready = bool(current["processor"] and current["board"] and current["bios"]
                         and any(row["capacity_bytes"] for row in current["slots"]))
            if save:
                if not ready:
                    raise ValueError("Wait for CPU, board, BIOS and memory inventory before saving")
                atomic(self.file, dict(boot=self.boot, captured=time.time(), hardware=current))
            baseline = None
            error = None
            if self.file.exists():
                try:
                    baseline = json.loads(self.file.read_bytes())
                    if (not isinstance(baseline, dict) or not isinstance(baseline.get("hardware"), dict)
                            or type(baseline.get("boot")) is not int):
                        raise ValueError("Invalid baseline")
                except (OSError, ValueError):
                    baseline = None
                    error = "Baseline unreadable. Save a new baseline after checking the hardware."
            changes = None
            if ready and baseline:
                changes = [key for key, value in current.items() if baseline["hardware"].get(key) != value]
            return {"current": current, "ready": ready, "prior": baseline,
                    "rebooted": bool(baseline and abs(self.boot-baseline.get("boot", self.boot)) > 3),
                    "changes": changes, "events": dict(self.events), "error": error}
