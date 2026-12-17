"""Cached Windows Task Manager-style measurements; never controls scheduling."""
import collections
import datetime as dt
import os
import threading
import time

import psutil
from windows_processes import process_snapshot
from disk_inventory import DiskRates, read_inventory
from hardware_inventory import InventoryCache, collect
from portable_hardware import ExtendedCache


class SystemMetrics:
    def __init__(self):
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.current = {"processes": [], "services": [], "history": [], "status": "COLLECTING"}
        self.previous_processes = {}
        self.previous_io = None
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
            drives, services, skipped = [], [], 0
            for part in psutil.disk_partitions():
                if "removable" in part.opts or not part.fstype:
                    continue
                try:
                    u = psutil.disk_usage(part.mountpoint)
                    drives.append({"mount": part.mountpoint, "filesystem": part.fstype,
                                   "total": u.total, "used": u.used, "free": u.free})
                except OSError:
                    pass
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
            interfaces = [{"name": name, "up": st.isup, "speed_mbps": st.speed,
                           "addresses": [a.address for a in psutil.net_if_addrs().get(name, []) if getattr(a.family, "name", "") in ["AF_INET", "AF_INET6"]]}
                          for name, st in psutil.net_if_stats().items()]
            with self.lock:
                swap = psutil.swap_memory()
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
        disks, disk_totals = self.disk_rates.sample(now, psutil.disk_io_counters(perdisk=True, nowrap=False))
        net = psutil.net_io_counters()
        rates = {**disk_totals, "net_recv_bps": None, "net_sent_bps": None}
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
        with self.lock:
            metadata = {row['key']: row for row in self.slow['disk_inventory']['disks']}
            disk_rows = [{**metadata.get(row['key'], {'model': 'Mapping unavailable', 'volumes': []}), **row} for row in disks]
            self.current = {"status": "READY", "sampled_at": at, "processes": sorted(rows, key=lambda p: p["ram_bytes"] or 0, reverse=True),
                            "process_count": len(rows), "thread_count": total_threads, "uptime_seconds": time.time()-psutil.boot_time(),
                            "memory": {"total": vm.total, "available": vm.available, "used": vm.total-vm.available,
                                       "pagefile_total": self.slow.get("pagefile_total"), "pagefile_used": self.slow.get("pagefile_used")},
                            "cpu_frequency_mhz": psutil.cpu_freq().current if psutil.cpu_freq() else None,
                            "io": rates, "disk_io": disk_rows, "history": list(self.history), **self.slow}

    def snapshot(self):
        with self.lock:
            return dict(self.current)
