"""Cached Windows Task Manager-style measurements; never controls scheduling."""
import collections
import datetime as dt
import os
import threading
import time

import psutil
from windows_processes import process_snapshot
from manager_views import AppHistory
from disk_inventory import DiskRates, read_inventory
from hardware_inventory import InventoryCache, collect
from portable_hardware import ExtendedCache


def _wifi_counters():
    # NET_LUID.Value stores IfType in the high 16 bits. Use the Windows
    # adapter type, even when the user has renamed the wireless interface.
    if os.name != "nt":
        return {}
    import ctypes
    convert = ctypes.windll.iphlpapi.ConvertInterfaceAliasToLuid
    counters = psutil.net_io_counters(pernic=True, nowrap=False)
    active = {}
    for name, status in psutil.net_if_stats().items():
        if not status.isup or name not in counters:
            continue
        luid = ctypes.c_uint64()
        if convert(name, ctypes.byref(luid)) == 0 and luid.value >> 48 == 71:  # IF_TYPE_IEEE80211
            row = counters[name]
            active[luid.value] = (row.bytes_recv, row.bytes_sent)
    return active


def _wifi_rates(now, previous):
    try:
        active = _wifi_counters()
    except (AttributeError, OSError, ValueError, RuntimeError, psutil.Error):
        active = {}
    rates = {"wifi_count": len(active), "wifi_recv_bps": None, "wifi_sent_bps": None}
    if active and previous and active.keys() == previous[1].keys():
        elapsed = now - previous[0]
        # A changed adapter set or a reset counter needs a new baseline.
        if elapsed > 0:
            for i, key in enumerate(("wifi_recv_bps", "wifi_sent_bps")):
                deltas = [pair[i] - previous[1][adapter][i] for adapter, pair in active.items()]
                if min(deltas) >= 0:
                    rates[key] = sum(deltas) / elapsed
    return rates, (now, active)


def volume_usage(inventory):
    """Read capacities for mapped disks without a second scan of every drive.

    On Windows, disk_partitions can hold the Python interpreter lock for
    seconds while waiting on a volume. The dashboard only displays mapped
    physical disks. WinDLL releases that lock around each system call.
    """
    result = []
    if os.name == "nt":
        import ctypes as ct
        kernel = ct.WinDLL("kernel32")
        read = kernel.GetDiskFreeSpaceExW
        read.argtypes = [ct.c_wchar_p] + [ct.POINTER(ct.c_uint64)] * 3
        info = kernel.GetVolumeInformationW
        info.argtypes = [ct.c_wchar_p, ct.c_wchar_p, ct.c_uint, ct.c_void_p,
                         ct.c_void_p, ct.c_void_p, ct.c_wchar_p, ct.c_uint]
        letters = {v for d in inventory.get("disks", []) for v in d["volumes"]}
        for letter in sorted(letters):
            mount = letter + "\\"
            if kernel.GetDriveTypeW(ct.c_wchar_p(mount)) != 3:  # DRIVE_FIXED
                continue
            total, free = ct.c_uint64(), ct.c_uint64()
            if read(mount, None, ct.byref(total), ct.byref(free)):
                fs = ct.create_unicode_buffer(64)
                info(mount, None, 0, None, None, None, fs, len(fs))
                result.append({"mount": mount, "filesystem": fs.value,
                               "total": total.value, "used": max(0, total.value-free.value),
                               "free": free.value})
        return result
    for part in psutil.disk_partitions():
        if "removable" in part.opts or not part.fstype:
            continue
        try:
            u = psutil.disk_usage(part.mountpoint)
            result.append({"mount": part.mountpoint, "filesystem": part.fstype,
                           "total": u.total, "used": u.used, "free": u.free})
        except OSError:
            pass
    return result


class SystemMetrics:
    def __init__(self):
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.current = {"processes": [], "services": [], "history": [], "status": "COLLECTING"}
        self.apps = AppHistory()
        self.previous_processes = {}
        self.previous_io = None
        self.previous_wifi = None
        self.disk_rates = DiskRates()
        self.hardware_inventory_cache = InventoryCache(collector=lambda: collect(stop=self.stop))
        self.extended_cache = ExtendedCache(stop=self.stop)
        self.history = collections.deque(maxlen=65)
        self.slow = {"drives": [], "interfaces": [], "services": [], "pagefile_total": None, "pagefile_used": None,
                     "disk_inventory": {"status": "COLLECTING", "disks": [], "error": None},
                     "hardware_inventory": self.hardware_inventory_cache.value,
                     "extended_observer": {"schema":"deus-task-manager/extended-observer/v3","providers":{}}}

    def start(self):
        threading.Thread(target=self.loop, daemon=True, name="Deus-system-counters").start()
        threading.Thread(target=self.slow_loop, daemon=True, name="Deus-system-inventory").start()

    def slow_loop(self):
        inventory, next_inventory = self.slow['disk_inventory'], 0
        while not self.stop.is_set():
            # Publish the first service list before waiting on hardware providers.
            services, skipped = [], 0
            if os.name == "nt":
                for service in psutil.win_service_iter():
                    if self.stop.is_set():
                        break
                    try:
                        # Query only displayed fields. as_dict() also requests the
                        # optional description; a disappearing service can throw a
                        # raw FileNotFoundError there and kill the inventory thread.
                        services.append({k: getattr(service, k)() for k in ["name", "display_name", "status", "start_type", "pid"]})
                    except (psutil.Error, OSError):
                        skipped += 1
            with self.lock:
                self.slow.update(services=services, services_skipped=skipped)
            if time.monotonic() >= next_inventory:
                inventory = read_inventory()
                next_inventory = time.monotonic() + 300
            if self.stop.is_set():
                break
            hardware_inventory = self.hardware_inventory_cache.refresh_if_due()
            if self.stop.is_set():
                break
            extended_observer = self.extended_cache.refresh()
            if self.stop.is_set():
                break
            drives = volume_usage(inventory)
            if self.stop.is_set():
                break
            addresses = psutil.net_if_addrs()
            interfaces = [{"name": name, "up": st.isup, "speed_mbps": st.speed,
                           "addresses": [a.address for a in addresses.get(name, []) if getattr(a.family, "name", "") in ["AF_INET", "AF_INET6"]]}
                          for name, st in psutil.net_if_stats().items()]
            swap = psutil.swap_memory()
            with self.lock:
                self.slow = {"drives": drives, "services": services, "interfaces": interfaces, "services_skipped": skipped,
                             "pagefile_total": swap.total, "pagefile_used": swap.used, "disk_inventory": inventory,
                             "hardware_inventory": hardware_inventory,
                             "extended_observer": extended_observer}
            self.stop.wait(15)

    def loop(self):
        while not self.stop.is_set():
            start = time.monotonic()
            try:
                self.sample(start)
            except Exception as e:
                with self.lock:
                    self.current = {**self.current, "status": "DEGRADED", "error": str(e)}
            self.stop.wait(max(.05, 1 - (time.monotonic() - start)))

    def sample(self, now):
        rows, prior, total_threads = [], {}, 0
        count = psutil.cpu_count() or 1
        if os.name == "nt":
            inventory = process_snapshot()
        else:
            inventory = []
            for p in psutil.process_iter(["pid", "name", "create_time", "memory_info", "cpu_times"]):
                try:
                    v=p.info;t=v["cpu_times"]
                    inventory.append({"pid":p.pid,"name":v["name"],"created":v["create_time"],
                                      "ram_bytes":v["memory_info"].rss if v["memory_info"] else None,
                                      "user_seconds":t.user if t else None,"kernel_seconds":t.system if t else None,
                                      "threads":None,"user":None,"status":"Observed"})
                except psutil.Error:pass
        for v in inventory:
            try:
                total_threads += v["threads"] or 0
                if v["user_seconds"] is None or v["created"] is None:
                    rows.append({**v,"cpu_percent":None,"kernel_percent":None})
                    continue
                key = (v["pid"], v["created"])
                prev = self.previous_processes.get(key)
                user = kernel = None
                if prev and now > prev[0]:
                    user = max(0, v["user_seconds"] - prev[1]) / (now-prev[0]) / count * 100
                    kernel = max(0, v["kernel_seconds"]-prev[2]) / (now-prev[0]) / count * 100
                prior[key] = (now, v["user_seconds"], v["kernel_seconds"])
                rows.append({**v,
                             "cpu_percent": user+kernel if user is not None else None,
                             "kernel_percent": kernel})
            except psutil.Error:
                continue
        self.previous_processes = prior
        self.apps.observe(rows)
        disks, disk_totals = self.disk_rates.sample(now, psutil.disk_io_counters(perdisk=True, nowrap=False))
        net = psutil.net_io_counters()
        rates = {**disk_totals, "net_recv_bps": None, "net_sent_bps": None}
        wifi, self.previous_wifi = _wifi_rates(now, self.previous_wifi)
        rates.update(wifi)
        if self.previous_io and net:
            elapsed = now-self.previous_io[0]
            if elapsed > 0:
                for k, value, old in [("net_recv_bps", net.bytes_recv, self.previous_io[1]),
                                      ("net_sent_bps", net.bytes_sent, self.previous_io[2])]:
                    rates[k] = max(0, value-old)/elapsed
        if net:
            self.previous_io = (now, net.bytes_recv, net.bytes_sent)
        vm = psutil.virtual_memory()
        at = dt.datetime.now(dt.timezone.utc).isoformat()
        self.history.append({"at": at, **rates, "disks": {row['key']: {
            'read_bps': row['read_bps'], 'write_bps': row['write_bps']} for row in disks}})
        freq = psutil.cpu_freq()
        with self.lock:
            metadata = {row['key']: row for row in self.slow['disk_inventory']['disks']}
            disk_rows = [{**metadata.get(row['key'], {'model': 'Mapping unavailable', 'volumes': []}), **row} for row in disks]
            self.current = {"status": "READY", "sampled_at": at, "processes": sorted(rows, key=lambda p: p["ram_bytes"] or 0, reverse=True),
                            "process_count": len(rows), "thread_count": total_threads, "uptime_seconds": time.time()-psutil.boot_time(),
                            "memory": {"total": vm.total, "available": vm.available, "used": vm.total-vm.available,
                                       "pagefile_total": self.slow.get("pagefile_total"), "pagefile_used": self.slow.get("pagefile_used")},
                            "cpu_frequency_mhz": freq.current if freq else None,
                            "io": rates, "disk_io": disk_rows, "history": list(self.history), **self.slow}

    def snapshot(self):
        with self.lock:
            return dict(self.current)


def read_ai_activity():
    """Optional local producer. Return only bounded, aggregate and lane counters."""
    import json
    import math
    from pathlib import Path

    home = os.environ.get("LOCALAPPDATA")
    if not home:
        return {"available": False}
    try:
        path = Path(home) / "DeusTaskManager" / "ai-telemetry.json"
        with path.open("rb") as handle:
            raw = handle.read(65537)
        if len(raw) > 65536:
            return {"available": False}
        data = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return {"available": False}
    if not isinstance(data, dict) or data.get("available") is not True:
        return {"available": False}

    def number(v):
        return v if type(v) in (int, float) and 0 <= v <= 1e16 and math.isfinite(v) else None

    def text(v):
        return v[:96] if isinstance(v, str) else ""

    stamp = number(data.get("sampled_at_ms"))
    if not stamp or not -1000 <= time.time()*1000 - stamp <= 8000:
        return {"available": False, "stale": True}
    info = {k: number(data.get(k)) for k in (
        "slots_total", "active_slots", "slots_queued", "aggregate_decode_tok_s",
        "requests_total", "context_native", "total_ctx_used", "prefilling_slots", "decoding_slots")}
    info.update(available=True, sampled_at_ms=stamp, loading=data.get("loading") is True,
                loaded=data.get("loaded") is not False, model=text(data.get("model")),
                service=text(data.get("service")), slots=[])
    slots = data.get("slots")
    for lane in (slots[:64] if isinstance(slots, list) else []):
        if isinstance(lane, dict):
            row = {k: number(lane.get(k)) for k in ("id", "tok_s", "generated", "ctx_used", "n_ctx", "ttft_s", "draft_accept_pct")}
            row.update(state=text(lane.get("state")), is_processing=lane.get("is_processing") is True)
            info["slots"].append(row)
    return info
