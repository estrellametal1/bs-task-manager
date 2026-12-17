"""Bounded passive telemetry. No hardware settings, solver imports or writes."""
from __future__ import annotations

import collections
import csv
import datetime as dt
import json
import math
import os
import shutil
import subprocess
import threading
import time
import importlib.util
import hashlib
from pathlib import Path

import psutil
from portable_subprocess import run_external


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


def query_gpu():
    executable = shutil.which("nvidia-smi")
    if not executable:
        return {"available": False, "reason": "nvidia-smi is not installed"}
    command = [executable, "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw,fan.speed,pstate", "--format=csv,noheader,nounits"]
    try:
        result = run_external(command, capture_output=True, text=True, timeout=3,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if result.returncode:
            return {"available": False, "reason": "NVIDIA telemetry query failed"}
        rows = list(csv.reader(result.stdout.splitlines()))
        if not rows or len(rows[0]) != 8:
            return {"available": False, "reason": "Unexpected NVIDIA telemetry format"}
        row = [x.strip() for x in rows[0]]
        return {"available": True, "sampled_at": stamp(), "name": row[0],
                "temperature_c": number(row[1]), "utilization_percent": number(row[2]),
                "vram_used_bytes": number(row[3]) * 1048576 if number(row[3]) is not None else None,
                "vram_total_bytes": number(row[4]) * 1048576 if number(row[4]) is not None else None,
                "power_w": number(row[5]), "fan_percent": number(row[6]), "pstate": row[7],
                "source": "nvidia-smi read-only query"}
    except (OSError, subprocess.TimeoutExpired):
        return {"available": False, "reason": "NVIDIA telemetry unavailable or query timed out"}


def per_cpu_percent(previous, current):
    # A topology/count change invalidates the counter interval, not the science.
    aligned = previous is not None and len(previous) == len(current)
    return [cpu_percent(previous[i] if aligned else None, value)
            for i, value in enumerate(current)]


def history_sample(sample):
    gpu = sample["gpu"]
    return {"at": sample["sampled_at"], "cpu_active": sample["cpu_active_percent"],
            "cpu_kernel": sample["cpu_kernel_percent"], "logical_cpus": sample["logical_cpus"],
            "ram": sample["ram_percent"], "gpu": gpu.get("utilization_percent"),
            "gpu_temperature": gpu.get("temperature_c"),
            "cpu_temperature": sample["cpu_sensors"].get("cpu_temperature_c"),
            "cpu_core_max": sample["cpu_sensors"].get("core_max_temp_c"),
            "cpu_core_average": sample["cpu_sensors"].get("core_average_temp_c"),
            "vram": 100*gpu["vram_used_bytes"]/gpu["vram_total_bytes"]
                if gpu.get("vram_total_bytes") and gpu.get("vram_used_bytes") is not None else None}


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
        self.current = {"sampled_at": None, "gpu": {"available": False, "reason": "Collecting first sample"},
                        "cpu_sensors": {"available": False, "reason": "Collecting first sample", "sensors": []}}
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
                gpu = query_gpu()
                with self.lock:
                    self.current["gpu"] = gpu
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
