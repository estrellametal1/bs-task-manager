"""Unprivileged NVML observer and user-click-only elevated controller bridge."""
import base64
import collections
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
import time
import uuid

import psutil
from gpu_backend import NvidiaGPU
from gpu_sensor_extension import read_extended_gpu
from gpu_broker import atomic, competing_controller
from gpu_policy import PRESETS, apex_authority, apex_for_probe, validate_settings
from gpu_workloads import OWNER_WORKLOADS, canonical_profile

HERE = Path(__file__).resolve().parent
TRIAL_PYTHON = Path(sys.executable)
FROZEN = bool(getattr(sys, "frozen", False))


def unfinished_session(root, device):
    """Only the newest session which actually prepared a write matters."""
    if not root.is_dir():
        return False
    for folder in sorted(root.glob("session_*"), key=lambda d: d.stat().st_mtime_ns, reverse=True):
        if not next(folder.glob("BEFORE_*.json"), None):
            continue
        try:
            spec = json.loads((folder/"SPEC.json").read_bytes())
        except (OSError, ValueError):
            continue
        if spec.get("uuid") == device:
            return not (folder/"CLOSED.json").exists()
    return False


def _session_closed_or_dead(folder):
    if (folder / "CLOSED.json").exists():
        return True
    status_file = folder / "STATUS.json"
    if status_file.is_file():
        try:
            status = json.loads(status_file.read_bytes())
        except (OSError, ValueError):
            return False
        pid = status.get("pid")
        created = status.get("created")
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
            if not psutil.pid_exists(pid):
                return True
            try:
                proc = psutil.Process(pid)
                if isinstance(created, (int, float)) and abs(proc.create_time() - created) > 0.01:
                    return True
            except psutil.NoSuchProcess:
                return True
            except psutil.Error:
                return False
    return False


def prune_closed_sessions(root, keep=5, active_dir=None):
    """Remove stale closed/dead session_* dirs older than the newest `keep` closed dirs."""
    root = Path(root)
    if not root.is_dir():
        return 0
    active_resolved = Path(active_dir).resolve() if active_dir is not None else None
    closed = []
    for folder in sorted(root.glob("session_*"), key=lambda d: d.stat().st_mtime_ns, reverse=True):
        if not folder.is_dir():
            continue
        try:
            if active_resolved is not None and folder.resolve() == active_resolved:
                continue
        except OSError:
            continue
        if _session_closed_or_dead(folder):
            closed.append(folder)
    removed = 0
    for folder in closed[max(0, int(keep)):]:
        try:
            shutil.rmtree(folder)
            removed += 1
        except OSError:
            pass
    return removed


class GPUControl:
    def __init__(self):
        self.token = secrets.token_hex(32)
        self.stop, self.lock = threading.Event(), threading.Lock()
        self._wake = threading.Event()
        self.command_lock = threading.Lock()
        self.sample = {"available": False, "error": "Collecting NVIDIA sample"}
        self.samples_by_uuid = {}
        self.history = collections.deque(maxlen=65)
        self.directory, self.last_request, self.waiting = None, None, None
        self.enable_error = None
        self.devices, self.other_devices, self.target = [], [], None
        self.last_probe = 0
        self._wmi_next_due = 0.0

    def start(self):
        threading.Thread(target=self.loop, daemon=True, name="Deus-NVML-readonly").start()

    def loop(self):
        from gpu_backend import enumerate_devices, _probe_handle_readonly, n as nvml_mod
        from telemetry import merge_gpu_inventories, query_windows_display_adapters
        gpu = None
        while not self.stop.is_set():
            self._wake.clear()
            try:
                if gpu is None or (self.target and gpu.uuid != self.target):
                    if gpu is not None:
                        gpu.close()
                        gpu = None
                    self.devices = enumerate_devices()
                    if not self.devices:
                        raise RuntimeError("No NVIDIA adapters found. Install a supported NVIDIA driver.")
                    gpu = NvidiaGPU(self.target or self.devices[0]["uuid"])
                    self.target = self.target or gpu.uuid
                value = gpu.probe()
                try:
                    value["extended_sensors"] = read_extended_gpu(gpu.handle)
                except Exception:
                    value["extended_sensors"] = {"status":"UNAVAILABLE","fields":{},"fans":[]}
                all_samples = {gpu.uuid: dict(value)}
                for dev in self.devices:
                    dev_uuid = dev.get("uuid")
                    if not dev_uuid or dev_uuid == gpu.uuid:
                        continue
                    try:
                        other_h = nvml_mod.nvmlDeviceGetHandleByUUID(dev_uuid)
                        other = _probe_handle_readonly(other_h, index=dev.get("index"), driver=value.get("driver"))
                        try:
                            other["extended_sensors"] = read_extended_gpu(other_h, nvml_mod)
                        except Exception:
                            other["extended_sensors"] = {"status": "UNAVAILABLE", "fields": {}, "fans": []}
                        all_samples[dev_uuid] = other
                    except Exception:
                        continue
                if time.monotonic() >= self._wmi_next_due:
                    try:
                        merged = merge_gpu_inventories(list(all_samples.values()), query_windows_display_adapters())
                        others = [g for g in merged if g.get("inventory_only")]
                        with self.lock:
                            self.other_devices = others
                    except Exception:
                        pass
                    self._wmi_next_due = time.monotonic() + 45.0
                with self.lock:
                    if self.target == gpu.uuid:
                        self.sample = value
                        self.samples_by_uuid = all_samples
                        self.history.append(value)
                        self.last_probe = time.monotonic()
            except Exception as error:
                if time.monotonic() >= self._wmi_next_due:
                    try:
                        merged = merge_gpu_inventories([], query_windows_display_adapters())
                        with self.lock:
                            self.other_devices = [g for g in merged if g.get("inventory_only")]
                    except Exception:
                        pass
                    self._wmi_next_due = time.monotonic() + 45.0
                with self.lock:
                    self.sample = {"available": False, "error": str(error), "sampled_at": time.time()}
                if gpu is not None:
                    try:
                        gpu.close()
                    except Exception:
                        pass
                    gpu = None
            wait_s = 1 if gpu else 5
            deadline = time.monotonic() + wait_s
            while not self.stop.is_set() and not self._wake.is_set():
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                self._wake.wait(min(0.15, rem))
        if gpu is not None:
            gpu.close()

    def select(self, device):
        if self.directory:
            raise ValueError("Exit this controller session before changing GPU")
        if device not in [d["uuid"] for d in self.devices]:
            raise ValueError("Choose an enumerated NVIDIA adapter")
        with self.lock:
            self.target = device
            self.history.clear()
            self.sample = {"available": False, "error": "Reading the selected adapter"}
            self.last_probe = 0
        self._wake.set()
        return {"state": "SELECTED", "selected": device}

    def get_sample_by_uuid(self, device_uuid):
        with self.lock:
            row = self.samples_by_uuid.get(device_uuid)
            return dict(row) if isinstance(row, dict) else None

    def snapshot(self, include_token=False):
        with self.lock:
            samples_map = {k: dict(v) for k, v in self.samples_by_uuid.items()}
            other_devs = [dict(x) for x in self.other_devices]
            value = {"sample": dict(self.sample), "history": list(self.history), "presets": PRESETS,
                     "gpus": list(samples_map.values()), "samples_by_uuid": samples_map,
                     "other_devices": other_devs,
                     "controller": {"state": "NOT_ENABLED", "writes_live_verified": False},
                     "auto_tuner": "Bounded 12-trial synthetic sweep of GPU core offsets or AI power ceilings; explicit Start only; restores stock; not scientific/game stability qualification",
                     "limits": "No voltage or startup changes. Above-factory power requires an explicit Apex sweep and separate approval to apply its measured result. Software guards cannot protect against crashes."}
        nv_devices = []
        for d in self.devices:
            uid = d.get("uuid")
            s_row = samples_map.get(uid) or {}
            nv_devices.append({
                **d,
                "id": uid or f"nvml:{d.get('index', 0)}",
                "vendor": "NVIDIA",
                "tunable": True,
                "read_only": False,
                "backend": "nvml",
                "temperature_c": s_row.get("temperature_c"),
                "utilization_percent": s_row.get("utilization_percent"),
                "power_w": s_row.get("power_w"),
                "power_limit_w": s_row.get("power_limit_w"),
                "vram_used_bytes": s_row.get("vram_used_bytes"),
                "vram_total_bytes": s_row.get("vram_total_bytes"),
            })
        all_devices = list(nv_devices)
        for pos, o in enumerate(other_devs):
            all_devices.append({
                "index": len(nv_devices) + pos,
                "id": o.get("id") or f"wmi:{pos}",
                "uuid": None,
                "name": o.get("name") or f"Display Adapter {pos}",
                "vendor": o.get("vendor") or "Other",
                "adapter_type": o.get("adapter_type") or "other",
                "driver": o.get("driver"),
                "windows_status": o.get("windows_status"),
                "pnp_device_id": o.get("pnp_device_id"),
                "adapter_ram_bytes": o.get("adapter_ram_bytes"),
                "tunable": False,
                "read_only": True,
                "backend": "wmi",
                "reason": o.get("reason") or "Non-NVIDIA / Windows display adapter (read-only)",
            })
        value["devices"] = nv_devices
        value["all_devices"] = all_devices
        value["selected"] = self.target
        if self.last_probe and time.monotonic()-self.last_probe > 5:
            value["sample"] = {"available": False, "error": "Stale GPU telemetry"}
        value["apex_limits_w"] = apex_for_probe(value["sample"])
        value["apex_available"] = bool(value["apex_limits_w"])
        if self.directory and (self.directory/"STATUS.json").is_file():
            try:
                state = json.loads((self.directory/"STATUS.json").read_text(encoding="utf-8"))
                process = psutil.Process(state["pid"])
                if abs(process.create_time()-state["created"]) > .01 or time.time()-state["updated_at"] > 52 and state["state"] in {"TUNING", "PREPARED"}:
                    raise ValueError("Controller identity/sample stale")
                if state.get("fan_curve"):
                    fans = (value["sample"].get("fans") or {}).get("values") or []
                    targets = {f.get("target_duty") for f in fans if f.get("policy")==1}
                    state["curve_target"] = next(iter(targets)) if len(targets)==1 else None
                value["controller"] = state
            except (OSError, ValueError, KeyError, psutil.Error) as error:
                value["controller"] = {"state": "UNAVAILABLE", "error": str(error)}
        elif self.waiting:
            value["controller"] = {"state": "WAITING_FOR_WINDOWS", "since": self.waiting,
                                   "note": "Approve the administrator prompt. No settings are applied by Enable."}
        if self.waiting and value["controller"]["state"] == "WAITING_FOR_WINDOWS" and time.time()-self.waiting > 90:
            value["controller"]["note"] = "Still awaiting Windows. Check the consent dialog. Exit the app before retrying."
        if self.enable_error and value["controller"]["state"] == "WAITING_FOR_WINDOWS":
            value["controller"] = {"state": "ENABLE_CANCELLED_OR_FAILED", "error": self.enable_error}
        if include_token:
            # Local dashboard only. The elevated broker still rechecks every write.
            try:
                value["competing_controllers"] = sorted(set(competing_controller()))
            except (psutil.Error, OSError):
                value["competing_controllers"] = None
            value["request_token"] = self.token
        return value

    def enable(self):
        state = self.snapshot()["controller"]["state"]
        if state not in {"NOT_ENABLED", "UNAVAILABLE", "STOPPED", "CONTROLLER_FAILED", "ENABLE_CANCELLED_OR_FAILED"}:
            raise ValueError("Controller is already enabled/pending")
        if self.waiting and not self.enable_error and not self.directory.joinpath("STATUS.json").exists():
            raise ValueError("An administrator request is already outstanding")
        if not self.snapshot()["sample"].get("available"):
            raise ValueError("NVIDIA readback unavailable")
        root = Path(os.environ["LOCALAPPDATA"])/"DeusTaskManager"/"GPU"
        root.mkdir(parents=True, exist_ok=True)
        reconcile = unfinished_session(root, self.sample["uuid"])
        prune_closed_sessions(root, keep=5, active_dir=self.directory)
        directory = root/("session_"+uuid.uuid4().hex); directory.mkdir()
        # Restrict this one session. No changes to global permissions or other files.
        system = Path(os.environ["SystemRoot"])/"System32"
        sid = subprocess.check_output([str(system/"whoami.exe"), "/user", "/fo", "csv", "/nh"], text=True).strip().split(",")[-1].strip('"')
        subprocess.run([str(system/"icacls.exe"), str(directory), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F",
                        "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"], check=True, capture_output=True)
        names = ["gpu_broker.py", "gpu_backend.py", "gpu_policy.py", "gpu_trial.py", "gpu_workloads.py"]
        if FROZEN:
            names = []
        spec = {"reconcile": reconcile, "uuid": self.sample["uuid"], "token": secrets.token_hex(32),
                "parent_pid": os.getpid(), "parent_created": psutil.Process().create_time(),
                "source_pins": {name: hashlib.sha256((HERE/name).read_bytes()).hexdigest() for name in names},
                "trial_python": str(TRIAL_PYTHON), "trial_python_sha256": hashlib.sha256(TRIAL_PYTHON.read_bytes()).hexdigest() if TRIAL_PYTHON.is_file() else None}
        atomic(directory/"SPEC.json", spec)
        quote = lambda x: "'"+str(x).replace("'", "''")+"'"
        arguments = f'"{HERE/"gpu_broker.py"}" --directory "{directory}"'
        if FROZEN:
            arguments = f'--gpu-broker --directory "{directory}"'
        script = f"$ErrorActionPreference='Stop'; Start-Process -FilePath {quote(sys.executable)} -ArgumentList {quote(arguments)} -Verb RunAs -WindowStyle Hidden"
        encoded = base64.b64encode(script.encode("utf-16le")).decode()
        enabler = subprocess.Popen([str(Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-WindowStyle", "Hidden", "-EncodedCommand", encoded],
                                   creationflags=subprocess.CREATE_NO_WINDOW, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.directory, self.waiting = directory, time.time()
        self.enable_error = None
        def completion():
            _, err = enabler.communicate()
            if enabler.returncode:
                self.enable_error = "Windows elevation was cancelled or launch failed. No settings were applied. " + err.decode(errors="replace")[-500:]
        threading.Thread(target=completion, daemon=True).start()
        return {"state": "WAITING_FOR_WINDOWS", "note": "Enable does not change settings"}

    def close(self, timeout=12):
        """Let the broker restore owned settings before its parent goes away."""
        with self.command_lock:
            self.stop.set()
            self._wake.set()
            directory = self.directory
            if not directory:
                return True
            atomic(directory/"STOP", {"at": time.time()})
            atomic(directory/"CANCEL", {"requested_at": time.time()})
        deadline = time.monotonic()+timeout
        while True:
            try:
                status = json.loads((directory/"STATUS.json").read_bytes())
                if status.get("state") == "STOPPED" and (directory/"CLOSED.json").is_file():
                    return True
                if status.get("state") == "RECOVERY_REQUIRED" and status.get("final"):
                    return False
            except (OSError, ValueError):
                if self.enable_error and not (directory/"REQUEST.json").exists():
                    return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(.1)

    def request(self, value):
        with self.command_lock:
            if self.stop.is_set():
                raise ValueError("Controller shutting down")
            return self._request(value)

    def _request(self, value):
        if isinstance(value, dict) and set(value) == {"action","device"} and value["action"] == "select":
            return self.select(value["device"])
        if not isinstance(value, dict) or set(value)-{"action", "settings", "profile", "acknowledge_risk", "acknowledge_upper_power", "prepare_stock"}:
            raise ValueError("Invalid GPU command")
        action = value.get("action")
        if "prepare_stock" in value:
            if not isinstance(value["prepare_stock"], bool):
                raise ValueError("prepare_stock must be a boolean")
            if action != "tune":
                raise ValueError("prepare_stock is only valid with action='tune'")
        if action == "enable":
            return self.enable()
        controller = self.snapshot()["controller"]
        state = controller["state"]
        if not self.directory or state in {"NOT_ENABLED", "WAITING_FOR_WINDOWS", "UNAVAILABLE", "STOPPED", "CONTROLLER_FAILED", "ENABLE_CANCELLED_OR_FAILED"}:
            raise ValueError("Enable the GPU controller and approve Windows first")
        if action == "cancel":
            atomic(self.directory/"CANCEL", {"requested_at": time.time()})
            return {"state": "CANCELLATION_REQUESTED"}
        if action == "fan_curve":
            from gpu_policy import curve_duty
            if set(value) != {"action","settings","acknowledge_risk"}:
                raise ValueError("A curve accepts only points and explicit confirmation")
            curve_duty(value["settings"], self.sample)
        if action in {"fan_max", "fan_auto"} and set(value) != {"action", "acknowledge_risk"}:
            raise ValueError("Fan-only commands accept no other settings")
        if action not in {"apply", "preset", "reset", "tune", "fan_max", "fan_auto", "fan_curve"} or value.get("acknowledge_risk") is not True:
            raise ValueError("Supported action and explicit risk acknowledgment required")
        if state == "RECOVERY_REQUIRED" and action != "reset":
            raise ValueError("Uncertain rollback: only explicit Stock reset is admitted")
        if state in {"PREPARED", "TUNING"}:
            raise ValueError("Controller busy; cancel or await readback")
        conflicts = competing_controller()
        if conflicts:
            raise ValueError("Another GPU controller is running: " + ", ".join(sorted(set(conflicts))))
        if self.last_request and time.time()-self.last_request["at"] < 2:
            raise ValueError("Await prior command acknowledgment")
        if self.last_request and self.snapshot()["controller"].get("id") != self.last_request["id"]:
            raise ValueError("Prior command lacks acknowledgment; no overwrite/retry")
        sample = self.sample
        if action != "reset" and self.last_probe and (
                time.monotonic()-self.last_probe > 5 or not sample.get("available")):
            raise ValueError("Live GPU telemetry required")
        authority = apex_authority(value, sample, controller)
        if action == "apply":
            validate_settings(value.get("settings"), sample, apex_w=authority)
        if action in {"preset", "tune"}:
            name = canonical_profile(value.get("profile"))
            if name not in (OWNER_WORKLOADS if action == "tune" else PRESETS):
                raise ValueError("Unknown GPU workload or preset")
            value = {**value, "profile": name}
        spec = json.loads((self.directory/"SPEC.json").read_text(encoding="utf-8"))
        job = {**value, "id": uuid.uuid4().hex, "token": spec["token"], "at": time.time()}
        if (self.directory/"CANCEL").exists():
            (self.directory/"CANCEL").unlink()
        atomic(self.directory/"REQUEST.json", job); self.last_request = job
        return {"state": "QUEUED", "id": job["id"]}
