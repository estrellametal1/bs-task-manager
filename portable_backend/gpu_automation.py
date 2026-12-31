"""Automatic, per-UUID orchestration of existing bounded GPU controllers."""
from copy import deepcopy
import hashlib
import json
import math
import secrets
import threading
import time
import uuid
from gpu_backend import NvidiaGPU, enumerate_devices
from gpu_broker import fan_targets
from gpu_control import GPUControl
from gpu_policy import apex_for_probe, matches, settings_for_preset, validate_settings, with_cooling
from gpu_workloads import idle_for_sweep

READY = {"READY", "IDLE", "APPLIED_READBACK_VERIFIED", "CANDIDATE_MEASURED", "NO_CONSISTENT_GAIN", "FIRMWARE_FANS_RESTORED", "BASELINE_RESTORED"}
ENABLE = {"NOT_ENABLED", "UNAVAILABLE", "STOPPED", "CONTROLLER_FAILED", "ENABLE_CANCELLED_OR_FAILED"}
TERMINAL = {"APPLIED_READBACK_VERIFIED", "CANDIDATE_MEASURED", "NO_CONSISTENT_GAIN", "FAILED", "RECOVERY_REQUIRED", "CONTROLLER_FAILED", "STOPPED"}
SETTLED = TERMINAL | {"FIRMWARE_FANS_RESTORED", "BASELINE_RESTORED"}

class UncertainOutcome(RuntimeError):
    pass

class Cancelled(RuntimeError):
    pass

def full_fans(sample):
    try:
        return fan_targets(sample, True)
    except (KeyError, TypeError, ValueError):
        return False

class GPUAutomation:
    def __init__(self, primary_gpu, ancilla, fans):
        self.primary, self.ancilla, self.fans = primary_gpu, ancilla, fans
        self.token = secrets.token_urlsafe(32)
        self._lock, self._discovery_lock = threading.RLock(), threading.Lock()
        self._dispatch_lock = threading.RLock()
        self._cancel = threading.Event()
        self._thread, self._closed = None, False
        self._pending_cancel = False
        self._cancel_outcome = None
        self._board_job = None
        self._controllers = {}
        self._devices, self._plan_at, self._plan_id = [], -100.0, None
        self._operation = {"id": None, "action": None, "active": False, "phase": "IDLE", "state": "IDLE", "error": None, "summary": "Ready. GPUs are chosen automatically."}

    def is_active(self):
        with self._lock:
            return bool(self._operation["active"] or self._thread and self._thread.is_alive())

    def blocks_ancilla(self):
        return self.is_active() and threading.current_thread() is not self._thread

    def _check_cancel(self):
        if self._cancel.is_set() or self._closed:
            raise Cancelled("Cancelled. Remaining GPUs were not started.")

    def _wait(self, seconds):
        if self._cancel.wait(seconds):
            self._check_cancel()

    def _update(self, device=None, **fields):
        with self._lock:
            if device is None:
                self._operation.update(fields)
            else:
                next(row for row in self._devices if row["uuid"] == device).update(fields)

    @staticmethod
    def _plan(sample, device):
        row = {"uuid": device["uuid"], "name": sample.get("name") or device.get("name") or "NVIDIA GPU", "eligible": False, "fan_supported": False, "profile": None, "plan": "", "reason": "", "state": "UNSUPPORTED", "fan_status": "NOT_STARTED", "result": None}
        row["capability"] = {"driver": sample.get("driver"), "power": {k: (sample.get("power") or {}).get(k) for k in ("default_w", "limits_w")}, "offset_bounds": {k: {n: (sample.get(k) or {}).get(n) for n in ("min", "max")} for k in ("core_offset", "memory_offset")}, "fan_limits": (sample.get("fans") or {}).get("limits_percent"), "fan_count": len((sample.get("fans") or {}).get("values") or [])}
        try:
            if not sample.get("available") or sample.get("uuid") != device["uuid"]:
                raise ValueError("Full device readback unavailable")
            fans = sample.get("fans") or {}
            low, high = fans.get("limits_percent", (None, None))
            row["fan_supported"] = bool(fans.get("values") and type(low) in (int, float) and type(high) in (int, float) and 0 <= low <= 100 <= high)
            if not row["fan_supported"]:
                raise ValueError("Verified 100% fan control is unavailable")
            stock = settings_for_preset("Stock", sample)
            validate_settings({**stock, "core_offset_mhz": 45}, sample)
            limits = apex_for_probe(sample)
            if limits:
                row.update(profile="Apex", plan=f"Apex: {limits[0]}–{limits[-1]} W, +0–45 MHz; measured FP16 AI test.")
            else:
                row.update(profile="Gaming", plan=f"Core tuning: factory {stock['power_limit_w']:g} W, +0–45 MHz; generic FP32 GPU test, not AI-workload-qualified.")
            row.update(eligible=True, state="READY")
        except (KeyError, TypeError, ValueError) as exc:
            row["reason"] = str(exc)
            row["plan"] = "Fan control only." if row["fan_supported"] else "Monitoring only."
        return row

    def _probe_devices(self):
        rows = []
        for device in enumerate_devices():
            if not device.get("uuid"):
                continue
            gpu = None
            try:
                gpu = NvidiaGPU(device["uuid"])
                rows.append(self._plan(gpu.probe(), device))
            except Exception as exc:
                rows.append({"uuid": device["uuid"], "name": device.get("name", "NVIDIA GPU"), "eligible": False, "fan_supported": False, "profile": None, "plan": "Monitoring only.", "reason": str(exc), "state": "UNSUPPORTED", "fan_status": "UNAVAILABLE", "result": None})
            finally:
                if gpu is not None:
                    gpu.close()
        for device in (self.primary.snapshot().get("other_devices") or []):
            key = device.get("id") or device.get("pnp_device_id") or device.get("name")
            if key:
                rows.append({"uuid": key, "name": device.get("name", "Display adapter"), "eligible": False, "fan_supported": False, "profile": None, "plan": "Monitoring only.", "reason": "No supported NVIDIA control interface.", "state": "UNSUPPORTED", "fan_status": "UNAVAILABLE", "result": None})
        present = {row["uuid"] for row in rows}
        owned = dict(self._controllers)
        if getattr(self.primary, "directory", None) and getattr(self.primary, "target", None):
            owned[self.primary.target] = self.primary
        for key in owned:
            if key not in present:
                rows.append({"uuid": key, "name": key, "eligible": False, "fan_supported": False, "profile": None, "plan": "Owned GPU currently unavailable.", "reason": "A controlled GPU disappeared; restoration is unconfirmed.", "state": "UNAVAILABLE", "fan_status": "UNAVAILABLE", "result": None})
        return rows

    @staticmethod
    def _fingerprint(rows):
        stable = [{k: row.get(k) for k in ("uuid", "name", "eligible", "fan_supported", "profile", "plan", "reason", "capability")} for row in rows]
        return hashlib.sha256(json.dumps(sorted(stable, key=lambda row: row["uuid"]), sort_keys=True, allow_nan=False).encode()).hexdigest()

    def snapshot(self, include_token=False):
        with self._lock:
            if self._pending_cancel and not (self._thread and self._thread.is_alive()) and self._cancellation_settled():
                self._pending_cancel = False
                outcome = self._cancel_outcome or {"phase": "STOPPED", "state": "UNCERTAIN", "summary": "Check each GPU's current readback."}
                self._operation.update(active=False, **outcome)
                self._operation["summary"] = "Cancellation settled. " + outcome["summary"]
        with self._discovery_lock:
            if not self.is_active() and time.monotonic() - self._plan_at >= 10:
                try:
                    rows = self._probe_devices()
                    with self._lock:
                        old = {row["uuid"]: row for row in self._devices}
                        for row in rows:
                            if row["uuid"] in old and self._operation["id"]:
                                for k in ("state", "fan_status", "result"):
                                    row[k] = old[row["uuid"]][k]
                        self._devices, self._plan_at = rows, time.monotonic()
                        self._plan_id = self._fingerprint(rows)
                except Exception as exc:
                    self._update(error=str(exc), summary="GPU discovery unavailable.")
        with self._lock:
            data = {"schema": "bs-gpu-automation/v1", "plan_id": self._plan_id, "devices": deepcopy(self._devices), "operation": deepcopy(self._operation)}
            data["operation"]["active"] = self.is_active()
        for row in data["devices"]:
            control = self._controllers.get(row["uuid"])
            if control is None:
                row.update(current_state="NOT_CONTROLLED", current_fan_status="UNKNOWN", current_summary="No automatic control session for this GPU.")
                continue
            try:
                snap = control.snapshot()
                sample = snap.get("sample") or {}
                if not sample.get("available") or sample.get("uuid") != row["uuid"]:
                    raise ValueError("Current GPU readback unavailable")
                if row.get("capability", {}).get("driver") and sample.get("driver") != row["capability"]["driver"]:
                    raise ValueError("GPU driver changed since the saved result")
                if (snap.get("controller") or {}).get("state") in {"RECOVERY_REQUIRED", "CONTROLLER_FAILED", "UNAVAILABLE", "STOPPED"}:
                    raise ValueError("GPU controller is unavailable or requires recovery")
                fan_state = "VERIFIED_100" if full_fans(sample) else "AUTO" if sample.get("fans", {}).get("values") and all(f.get("policy") == 0 for f in sample["fans"]["values"]) else "MANUAL"
                row["current_fan_status"] = fan_state
                expected = (row.get("result") or {}).get("applied_settings")
                if expected:
                    good = matches(expected, sample)
                    row.update(current_state="VERIFIED" if good else "CHANGED", current_summary="Current readback matches the applied settings." if good else "Settings changed since this result; the saved result is historical.")
                else:
                    row.update(current_state="OBSERVED", current_summary="Current GPU fans: " + fan_state.replace("_", " ") + ".")
            except Exception as exc:
                row.update(current_state="UNAVAILABLE", current_fan_status="UNAVAILABLE", current_summary=str(exc))
        if include_token:
            data["request_token"] = self.token
        return data

    def request(self, payload):
        if not isinstance(payload, dict) or set(payload) - {"action", "plan_id", "acknowledge_risk", "acknowledge_upper_power", "include_hygiene"}:
            raise ValueError("Unsupported automatic tuner arguments")
        action = payload.get("action")
        if action == "cancel":
            if set(payload) != {"action"}:
                raise ValueError("Cancel accepts only an action")
            with self._dispatch_lock:
                self._cancel.set()
                for control in list(self._controllers.values()):
                    try:
                        if getattr(control, "last_request", None) or control.snapshot().get("controller", {}).get("state") in {"TUNING", "PREPARED"}:
                            control.request({"action": "cancel"})
                    except Exception:
                        pass
            with self._lock:
                return {"ok": True, "cancelled": True, "operation": deepcopy(self._operation)}
        if action not in {"start", "fans", "reset"} or payload.get("acknowledge_risk") is not True:
            raise ValueError("Choose start, fans, or reset with explicit acknowledgment")
        for key in ("include_hygiene", "acknowledge_upper_power"):
            if key in payload and not isinstance(payload[key], bool):
                raise ValueError(key + " must be a boolean")
        with self._discovery_lock:
            with self._lock:
                if self._closed or self.is_active():
                    raise RuntimeError("Automatic tuner is closed or already running")
            rows = self._probe_devices()
            plan_id = self._fingerprint(rows)
            if not payload.get("plan_id") or payload["plan_id"] != plan_id or payload["plan_id"] != self._plan_id:
                self._plan_at = -100.0
                raise ValueError("GPU plan changed or expired. Review the refreshed automatic plan and try again.")
            if action == "start" and not any(row["eligible"] for row in rows):
                raise ValueError("No GPU has the required fan, clock, and power readback")
            if action == "fans" and not any(row["fan_supported"] for row in rows) and not (self.fans is not None and self.fans.snapshot().get("available")):
                raise ValueError("No supported fan controller is available")
            if action == "start" and any(row["eligible"] and row["profile"] == "Apex" for row in rows) and payload.get("acknowledge_upper_power") is not True:
                raise ValueError("Apex requires explicit upper-power acknowledgment")
            with self._lock:
                if self._closed or self.is_active():
                    raise RuntimeError("Automatic tuner is closed or already running")
                self._devices = rows
                self._cancel.clear()
                self._pending_cancel, self._cancel_outcome = False, None
                self._board_job = None
                self._operation = {"id": uuid.uuid4().hex, "action": action, "active": True, "phase": "PREPARING", "state": "RUNNING", "error": None, "summary": "Preparing automatic device controls."}
                self._thread = threading.Thread(target=self._run, args=(action, dict(payload)), name="BS-Automatic-GPU-Tuner", daemon=True)
                self._thread.start()
                operation = deepcopy(self._operation)
        return {"ok": True, "started": True, "operation": operation}

    def _control(self, device):
        key = device["uuid"]
        if key in self._controllers:
            return self._controllers[key]
        primary = self.primary.snapshot()
        if key == (primary.get("selected") or (primary.get("sample") or {}).get("uuid")):
            control = self.primary
        else:
            control = GPUControl()
            control.target = key
            control.start()
        self._controllers[key] = control
        return control

    def _snapshot_for(self, control, key):
        snap = control.snapshot()
        sample = snap.get("sample") or {}
        selected = snap.get("selected") or sample.get("uuid")
        if selected and selected != key or sample.get("available") and sample.get("uuid") != key:
            raise UncertainOutcome("GPU identity changed; remaining operations stopped")
        expected = next((row.get("capability", {}).get("driver") for row in self._devices if row["uuid"] == key), None)
        if sample.get("available") and expected and sample.get("driver") != expected:
            raise UncertainOutcome("GPU driver changed; review the refreshed plan before retrying")
        bounds = next((row.get("capability") for row in self._devices if row["uuid"] == key), None)
        if sample.get("available") and bounds and self._plan(sample, {"uuid": key})["capability"] != bounds:
            raise UncertainOutcome("GPU capability limits changed; review the refreshed plan before retrying")
        return snap

    def _enable(self, control, key, recovery=False):
        deadline, requested = time.monotonic() + 100, False
        while time.monotonic() < deadline:
            self._check_cancel()
            snap = self._snapshot_for(control, key)
            state = (snap.get("controller") or {}).get("state")
            if state in READY or recovery and state in {"RECOVERY_REQUIRED", "FAILED"}:
                if snap.get("sample", {}).get("available"):
                    return snap
            if state == "RECOVERY_REQUIRED":
                raise RuntimeError("An earlier session needs an explicit Reset to stock")
            if state in ENABLE and not requested and snap.get("sample", {}).get("available"):
                self._update(key, state="WAITING_FOR_WINDOWS")
                with self._dispatch_lock:
                    self._check_cancel()
                    control.request({"action": "enable"})
                requested = True
            elif requested and state == "ENABLE_CANCELLED_OR_FAILED":
                raise RuntimeError("Windows controller approval was cancelled or failed")
            elif state in {"PREPARED", "TUNING"}:
                raise RuntimeError("A GPU command is already running")
            self._wait(.25)
        raise UncertainOutcome("Controller enable timed out; check Windows approval before retrying")

    def _submit(self, control, key, payload, timeout=25):
        self._check_cancel()
        deadline = time.monotonic() + 7
        while True:
            snap = self._snapshot_for(control, key)
            prior = getattr(control, "last_request", None)
            spaced = not prior or time.time() - prior.get("at", 0) >= 2.05
            acked = not prior or snap.get("controller", {}).get("id") == prior.get("id")
            if spaced and acked:
                break
            if time.monotonic() >= deadline:
                raise UncertainOutcome("Previous GPU command is not acknowledged; no command retried")
            self._wait(.2)
            self._check_cancel()
        with self._dispatch_lock:
            self._check_cancel()
            reply = control.request(payload)
        if not isinstance(reply, dict) or reply.get("state") != "QUEUED" or not reply.get("id"):
            raise UncertainOutcome("GPU queue acknowledgment missing; no automatic retry")
        job_id, deadline = reply["id"], time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._check_cancel()
            result = self._snapshot_for(control, key).get("controller") or {}
            if result.get("id") == job_id:
                state = result.get("state")
                if state in {"RECOVERY_REQUIRED", "CONTROLLER_FAILED", "STOPPED"}:
                    raise UncertainOutcome(result.get("error") or "GPU stopped without a verified result")
                if state == "FAILED":
                    raise RuntimeError(result.get("error") or "GPU command failed")
                if state in TERMINAL:
                    return result
                if state == "TUNING":
                    self._update(key, state="TUNING", result={"summary": f"Testing {result.get('completed_trials', 0)}/{result.get('total_trials', 12)} trials."})
            self._wait(.25)
        try:
            control.request({"action": "cancel"})
        except Exception:
            pass
        raise UncertainOutcome("GPU result timed out; cancellation requested, remaining devices stopped")

    def _board(self, preset):
        if self.fans is None:
            self._update(board_fans={"state": "UNSUPPORTED", "summary": "Motherboard fan control unavailable."})
            return
        before = self.fans.snapshot()
        if not before.get("available"):
            self._update(board_fans={"state": "UNSUPPORTED", "summary": before.get("error") or "Motherboard fan control unavailable."})
            return
        self._check_cancel()
        with self._dispatch_lock:
            self._check_cancel()
            job = self.fans.request(preset)
            self._board_job = job.get("id")
        if not job.get("id"):
            raise UncertainOutcome("ASUS queue acknowledgment missing")
        self._update(board_fans={"state": "WAITING_FOR_WINDOWS", "summary": "Waiting for ASUS fan readback."})
        deadline = time.monotonic() + 105
        while time.monotonic() < deadline:
            self._check_cancel()
            result = self.fans.snapshot().get("last_request") or {}
            if result.get("id") == job["id"]:
                state = result.get("state")
                if state in {"UNCERTAIN", "RECOVERY_REQUIRED"}:
                    self._update(board_fans={"state": state, "error": result.get("error")})
                    raise UncertainOutcome("ASUS fan outcome uncertain; GPU tuning was not started")
                if state != "WAITING_FOR_WINDOWS":
                    expected = {"FULL_DUTY_READBACK_CONFIRMED"} if preset == "Full Blast" else {"COMMAND_ACCEPTED_CURVES_READ_BACK", "FULL_DUTY_READBACK_CONFIRMED"}
                    good = state in expected
                    self._update(board_fans={"state": state, "summary": "ASUS saved fan curves verified." if good else "ASUS fan setting was not verified.", "error": result.get("error")})
                    if not good:
                        raise RuntimeError("ASUS fan setting was not verified; GPU tuning was not started")
                    return
            self._wait(.3)
        raise UncertainOutcome("ASUS result timed out; remaining operations stopped")

    def _tune(self, control, row):
        key, profile = row["uuid"], row["profile"]
        sample = self._snapshot_for(control, key).get("sample") or {}
        temp = sample.get("temperature_c")
        if type(temp) not in (int, float) or not math.isfinite(temp) or not 0 < temp < 65:
            raise RuntimeError("Wait for GPU temperature below 65 °C")
        idle_for_sweep(sample)
        self._update(key, state="TUNING", result={"summary": row["plan"]})
        command = {"action": "tune", "profile": profile, "acknowledge_risk": True, "prepare_stock": True}
        if profile == "Apex":
            command["acknowledge_upper_power"] = True
        result = self._submit(control, key, command, timeout=425)
        if result.get("stock_restored") is not True:
            raise UncertainOutcome("The measured test did not confirm stock restoration")
        if result["state"] == "NO_CONSISTENT_GAIN":
            self._update(key, state="NO_GAIN", result={"summary": "No repeatable gain; stock retained with 100% fans.", "applied": False, "candidate": result})
            return
        if result["state"] != "CANDIDATE_MEASURED" or not isinstance(result.get("settings"), dict):
            raise UncertainOutcome("Measured candidate is incomplete")
        deadline = time.monotonic() + 6
        while True:
            self._check_cancel()
            sample = self._snapshot_for(control, key).get("sample") or {}
            try:
                if matches(with_cooling(settings_for_preset("Stock", sample), True), sample):
                    break
            except (KeyError, ValueError, TypeError):
                pass
            if time.monotonic() >= deadline:
                raise UncertainOutcome("Fresh stock and full-fan readback unavailable before candidate apply")
            self._wait(.25)
        self._update(key, state="APPLYING")
        command = {"action": "apply", "settings": with_cooling(result["settings"], True), "acknowledge_risk": True}
        if profile == "Apex":
            command.update(profile="Apex", acknowledge_upper_power=True)
        applied = self._submit(control, key, command)
        if applied.get("state") != "APPLIED_READBACK_VERIFIED" or not full_fans(applied.get("after") or {}):
            raise UncertainOutcome("Candidate or 100% fan readback was not verified")
        settings = applied.get("settings") or command["settings"]
        qualification = "FP16 AI test" if profile == "Apex" else "generic FP32 test; AI workload not qualified"
        self._update(key, state="APPLIED", result={"summary": f"Verified {settings['power_limit_w']:g} W, +{settings['core_offset_mhz']} MHz; {qualification}.", "applied": True, "applied_settings": settings, "candidate": result})

    def _run(self, action, options):
        errors, completed, previous_auto, current = [], 0, None, None
        try:
            if self.ancilla is not None:
                previous_auto = self.ancilla.autopilot.is_enabled()
                self.ancilla.set_autopilot(False)
                self.ancilla._gpu_policy(True)
            self._update(phase="RESETTING" if action == "reset" else "COOLING")
            for row in list(self._devices):
                self._check_cancel()
                current = row["uuid"]
                if not row["fan_supported"]:
                    if action == "reset" and (current in self._controllers or current == getattr(self.primary, "target", None) and getattr(self.primary, "directory", None)):
                        errors.append(row["name"] + ": owned GPU restoration is unconfirmed; readback unavailable")
                        self._update(current, state="UNCONFIRMED", result={"error": "Owned GPU restoration unconfirmed; current capability readback unavailable."})
                    continue
                try:
                    control = self._control(row)
                    self._enable(control, current, recovery=action == "reset")
                    self._update(current, state="RESETTING" if action == "reset" else "COOLING")
                    result = self._submit(control, current, {"action": "reset" if action == "reset" else "fan_max", "acknowledge_risk": True})
                    if result.get("state") != "APPLIED_READBACK_VERIFIED":
                        raise UncertainOutcome("GPU change readback was not verified")
                    if action != "reset" and not full_fans(result.get("after") or {}):
                        raise UncertainOutcome("100% GPU fan readback missing")
                    self._update(current, state="RESET" if action == "reset" else "COOLING_READY", fan_status="AUTO" if action == "reset" else "VERIFIED_100", result={"summary": "Stock settings verified." if action == "reset" else "All GPU fan targets verified at 100%."})
                    completed += 1
                except (UncertainOutcome, Cancelled):
                    raise
                except Exception as exc:
                    errors.append(row["name"] + ": " + str(exc))
                    self._update(current, state="FAILED", fan_status="UNCONFIRMED", result={"error": str(exc)})
            current = None
            self._board("Regular" if action == "reset" else "Full Blast")
            if action == "reset" and self.ancilla is not None:
                self._check_cancel()
                result = self.ancilla.restore_baseline()
                if not result.get("ok"):
                    errors.append(result.get("summary") or "CPU baseline restoration unconfirmed")
            if action == "start":
                ready = [row for row in self._devices if row["eligible"] and row["state"] == "COOLING_READY"]
                if not ready:
                    raise RuntimeError("No GPU has verified cooling for tuning")
                if self.ancilla is not None:
                    result = self.ancilla.apply_stance("apex", respect_manual_gpu=True, include_hygiene=options.get("include_hygiene", False), source="automatic_tuner")
                    if not result.get("ok"):
                        raise RuntimeError(result.get("summary") or "CPU performance policy failed")
                self._update(phase="TUNING")
                for row in ready:
                    current = row["uuid"]
                    self._check_cancel()
                    try:
                        self._tune(self._controllers[current], row)
                    except (UncertainOutcome, Cancelled):
                        raise
                    except Exception as exc:
                        errors.append(row["name"] + ": " + str(exc))
                        self._update(current, state="FAILED", result={"error": str(exc)})
                current = None
            self._update(phase="COMPLETE", state="PARTIAL" if errors else "COMPLETED", error="; ".join(errors) or None, summary="Finished with device-specific issues." if errors else "Finished. See each GPU result.")
        except Cancelled as exc:
            self._update(phase="CANCELLED", state="CANCELLED", error=None, summary=str(exc))
            if current:
                self._update(current, state="CANCELLED", result={"summary": "Cancellation requested; check readback."})
        except Exception as exc:
            uncertain = isinstance(exc, UncertainOutcome)
            if uncertain:
                self._cancel.set()
            self._update(phase="STOPPED", state="UNCERTAIN" if uncertain else "PARTIAL" if completed else "FAILED", error=str(exc), summary="Remaining GPU operations stopped.")
            if current:
                self._update(current, state="UNCERTAIN" if uncertain else "FAILED", result={"error": str(exc)})
        finally:
            if self._cancel.is_set():
                self.request({"action": "cancel"})
                deadline = time.monotonic() + 15
                while not self._cancellation_settled() and time.monotonic() < deadline:
                    time.sleep(.1)
                self._pending_cancel = not self._cancellation_settled()
                if self._pending_cancel:
                    self._cancel_outcome = {key: self._operation[key] for key in ("phase", "state", "summary")}
                    self._update(state="UNCERTAIN", phase="CANCELLING", summary="Waiting for GPU cancellation readback; new operations remain blocked.")
            with self._lock:
                if self._operation["state"] in {"CANCELLED", "UNCERTAIN", "PARTIAL", "FAILED"}:
                    for row in self._devices:
                        if row["state"] == "READY":
                            row.update(state="SKIPPED", result={"summary": "Not started."})
                        elif action == "start" and row["state"] == "COOLING_READY" and row["eligible"]:
                            row["result"] = {"summary": "100% fans verified; tuning not started."}
            if previous_auto is True and self.ancilla is not None and not self._closed:
                try:
                    self.ancilla.set_autopilot(True)
                except Exception as exc:
                    self._update(error=(self._operation.get("error") or "") + " Autopilot restore failed: " + str(exc))
            self._update(active=self._pending_cancel)

    def _cancellation_settled(self):
        if self._board_job and self.fans is not None:
            try:
                status = self.fans.snapshot().get("last_request") or {}
                if status.get("id") != self._board_job or status.get("state") in {None, "WAITING_FOR_WINDOWS", "UNCERTAIN", "RECOVERY_REQUIRED"}:
                    return False
            except Exception:
                return False
        for control in list(self._controllers.values()):
            prior = getattr(control, "last_request", None)
            if not prior:
                continue
            try:
                status = control.snapshot().get("controller") or {}
                if status.get("id") != prior.get("id") or status.get("state") not in SETTLED:
                    return False
            except Exception:
                return False
        return True

    def close(self):
        self._closed = True
        self.request({"action": "cancel"})
        if self._thread is not None:
            self._thread.join(timeout=8)
        clean = not (self._thread and self._thread.is_alive())
        for control in list(self._controllers.values()):
            if control is self.primary:
                continue
            try:
                clean = bool(control.close()) and clean
            except Exception:
                clean = False
        return clean
