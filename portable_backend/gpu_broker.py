"""User-approved elevated GPU controller; fixed file IPC, no network listener.

Reads only typed commands. A driver/host crash can defeat a software watchdog;
this is NOT hardware fail-safe protection. No voltage writes or startup OC.
"""
import argparse
import sys
import ctypes
import hashlib
import json
import math
import os
import re
from pathlib import Path
import subprocess
import time

import psutil
from gpu_backend import NvidiaGPU
from gpu_workloads import (AI, APEX, APEX_OFFSETS, REPEATS, OWNER_WORKLOADS, canonical_profile,
                           ai_limits, idle_for_sweep, is_idle_utilization, select_ai_candidate, select_apex_candidate)
from gpu_policy import (current_settings, apex_authority, apply_transaction, matches, settings_for_preset,
                        validate_settings, with_cooling, write_settings)

HERE = Path(__file__).resolve().parent


class RecoveryRequired(RuntimeError):
    pass


def atomic(path, value):
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(value, f, allow_nan=False, indent=2)
        f.flush(); os.fsync(f.fileno())
    # A Windows reader can briefly deny delete sharing on the previous
    # snapshot. Keep that complete file visible until atomic replacement.
    for delay in (.005, .010, .020, .040, .080, .100, None):
        try:
            os.replace(temp, path)
            return
        except OSError as exc:
            if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)


def competing_controller():
    names = {"msiafterburner.exe", "evgaprecisionx.exe", "precisionx1.exe", "gpu tweak iii.exe", "gputweakii.exe"}
    return [p.info["name"] for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() in names]


def parent_alive(spec):
    try:
        return abs(psutil.Process(spec["parent_pid"]).create_time()-spec["parent_created"]) < .01
    except psutil.Error:
        return False


def restore_stock(gpu, stock, *, apex=False):
    """On an Apex exit, attempt every restoration independently, even after a fan or clock error."""
    try:
        if apex:
            errors = []
            for setter, args in ((gpu.set_power, (stock["power_limit_w"],)),
                                 (gpu.set_offset, ("core_offset_mhz", 0)),
                                 (gpu.set_offset, ("memory_offset_mhz", 0)),
                                 (gpu.set_fans, (stock.get("fan_percent"),))):
                try:
                    setter(*args)
                except Exception as error:
                    errors.append(error)
            if errors:
                raise errors[0]
        else:
            write_settings(gpu, stock)
        if not matches(stock, gpu.probe()):
            raise RuntimeError("Stock readback mismatch")
    except Exception as exc:
        raise RecoveryRequired("Stock restoration failed. Reconcile GPU settings.") from exc


def wait_between_trials(gpu, previous, guard):
    """Require successive quiet samples between trials as load and clocks fall."""
    quiet = 0
    for _ in range(40):
        time.sleep(.15)
        guard()
        sample = gpu.probe()
        if not matches(previous, sample):
            raise RuntimeError("GPU settings changed between Apex trials")
        temp = sample.get("temperature_c")
        if isinstance(temp, bool) or not isinstance(temp, (int, float)) or not math.isfinite(temp) or not 0 < temp < 75:
            raise RuntimeError("AI thermal stop before next trial")
        load = sample.get("utilization_percent")
        if isinstance(load, bool) or not isinstance(load, (int, float)) or not math.isfinite(load) or not 0 <= load <= 100:
            raise ValueError("Invalid utilization while checking for idle")
        if "power_w" in sample and sample["power_w"] is not None:
            pw = sample["power_w"]
            if isinstance(pw, bool) or not isinstance(pw, (int, float)) or not math.isfinite(pw) or pw <= 0:
                raise ValueError("Invalid power reading while checking for idle")
        has_vram = "vram_total_bytes" in sample and "vram_used_bytes" in sample
        if has_vram:
            total, used = sample["vram_total_bytes"], sample["vram_used_bytes"]
            if (isinstance(total, bool) or isinstance(used, bool)
                    or not isinstance(total, (int, float)) or not isinstance(used, (int, float))
                    or not math.isfinite(total) or not math.isfinite(used)
                    or not 0 <= used < total * .8 or total - used < 2 * 1024**3):
                raise RuntimeError("GPU memory pressure resumed between trials")
        if not is_idle_utilization(sample):
            quiet = 0
            continue
        if has_vram:
            idle_for_sweep(sample)
        quiet += 1
        if quiet == 2:
            guard()
            return
    raise RuntimeError("No two consecutive idle GPU samples between Apex trials")


def _check_admission_vram(sample):
    total, used = sample.get("vram_total_bytes"), sample.get("vram_used_bytes")
    if (isinstance(total, bool) or isinstance(used, bool)
            or not isinstance(total, (int, float)) or not isinstance(used, (int, float))
            or not math.isfinite(total) or not math.isfinite(used)
            or not (0 <= used < total and total - used >= 2 * 1024**3 and used < total * .8)):
        raise ValueError("Close GPU workloads and release model memory before AI tuning")


def _valid_admission_metrics(sample):
    temp = sample.get("temperature_c")
    if isinstance(temp, bool) or not isinstance(temp, (int, float)) or not math.isfinite(temp) or not 0 < temp < 65:
        return False
    util = sample.get("utilization_percent")
    if isinstance(util, bool) or not isinstance(util, (int, float)) or not math.isfinite(util) or not 0 <= util <= 100:
        return False
    if "power_w" in sample and sample["power_w"] is not None:
        pw = sample["power_w"]
        if isinstance(pw, bool) or not isinstance(pw, (int, float)) or not math.isfinite(pw) or pw <= 0:
            return False
    return True


def _settle_eligible(sample):
    if not sample.get("pstate"):
        return False
    power_obj = sample.get("power")
    raw_default = power_obj.get("default_w") if isinstance(power_obj, dict) else None
    default_w = float(raw_default) if (not isinstance(raw_default, bool) and isinstance(raw_default, (int, float)) and math.isfinite(raw_default) and raw_default > 0) else 450.0
    pw = sample.get("power_w")
    if pw is not None:
        if isinstance(pw, bool) or not isinstance(pw, (int, float)) or not math.isfinite(pw) or pw <= 0:
            return False
        if pw > max(95.0, 0.25 * default_w):
            return False
    return True


def tune(gpu, spec, directory, job, publish, *, go_cooling=False):
    profile = canonical_profile(job.get("profile"))
    if profile not in OWNER_WORKLOADS:
        raise ValueError("Choose Gaming, Math & Science, AI Work or Apex")
    precision = OWNER_WORKLOADS[profile]
    ai, apex = profile in (AI, APEX), profile == APEX
    before = gpu.probe()
    upper = apex_authority({**job, "action": "tune"}, before)
    stock = settings_for_preset("Stock", before)
    stock_cooling = with_cooling(stock, go_cooling)
    if not matches(stock_cooling, before):
        raise ValueError("Restore Stock and reconcile readback before tuning")
    if competing_controller():
        raise ValueError("Close other GPU tuning controllers first")
    if not _valid_admission_metrics(before):
        raise ValueError("Tuner requires an idle GPU below 65 C at admission")
    if ai or "vram_used_bytes" in before:
        _check_admission_vram(before)
    if not is_idle_utilization(before):
        if _settle_eligible(before):
            for _ in range(8):
                time.sleep(.25)
                if competing_controller():
                    raise ValueError("Close other GPU tuning controllers first")
                before = gpu.probe()
                if not matches(stock_cooling, before):
                    raise ValueError("Restore Stock and reconcile readback before tuning")
                if not _valid_admission_metrics(before):
                    raise ValueError("Tuner requires an idle GPU below 65 C at admission")
                if ai or "vram_used_bytes" in before:
                    _check_admission_vram(before)
                if is_idle_utilization(before):
                    break
        if not is_idle_utilization(before):
            raise ValueError("Tuner requires an idle GPU below 65 C at admission")
    if ai or "vram_used_bytes" in before:
        idle_for_sweep(before)
    if ai:
        caps = {w: w for w in upper} if apex else ai_limits(before["power"])
        candidates = list(caps)
        offsets = dict(zip(candidates, APEX_OFFSETS)) if apex else dict.fromkeys(candidates, 0)
    else:
        candidates = [0, 15, 30, 45]
    python = Path(spec["trial_python"])
    if not python.is_file() or hashlib.sha256(python.read_bytes()).hexdigest() != spec["trial_python_sha256"]:
        raise ValueError("Tuner interpreter pin mismatch")
    trials, started = [], time.monotonic()
    # Rotate the caps across repeats so the lowest cap is not always measured last.
    plan = ([(cap, r) for r in range(REPEATS) for cap in candidates[r:]+candidates[:r]]
            if ai else [(off, r) for off in candidates for r in range(REPEATS)])
    def guard():
        if (time.monotonic()-started >= 360 or not parent_alive(spec) or (directory/"CANCEL").exists()
                or (directory/"STOP").exists()):
            raise RuntimeError("Tuning cancelled or 360-second budget exhausted")
        if competing_controller():
            raise RuntimeError("Competing GPU controller detected during tuning")
    changed = False
    previous = stock_cooling
    try:
        for candidate, repeat in plan:
            guard()
            offset = offsets[candidate] if ai else candidate
            settings = {**stock_cooling, "core_offset_mhz": offset}
            if apex:
                settings.update(fan_mode="manual", fan_percent=100)
            if trials:
                if ai:
                    if apex:
                        wait_between_trials(gpu, previous, guard)
                    else:
                        time.sleep(1.25)
                        guard()
                        wait_between_trials(gpu, previous, guard)
                else:
                    wait_between_trials(gpu, previous, guard)
            elif ai:
                guard()
                check = gpu.probe()
                idle_for_sweep(check)
                if apex and not matches(previous, check):
                    raise RuntimeError("GPU settings changed between Apex trials")
                if not 0 < check["temperature_c"] < 75:
                    raise RuntimeError("AI thermal stop before next trial")
            if ai:
                settings["power_limit_w"] = caps[candidate]
            if ai or repeat == 0:
                changed = True
                applied = apply_transaction(gpu, settings, apex_w=candidate if apex else None)
                if applied["state"] != "APPLIED_READBACK_VERIFIED":
                    raise RuntimeError(f"GPU setting not verified: {applied['state']}")
                previous = settings
            guard()
            watts, temperatures = [], []
            prefix = directory/f"trial_{job['id']}_{candidate}_{repeat}"
            output = prefix.with_suffix(".json")
            with prefix.with_suffix(".log").open("wb") as log:
                env = {**os.environ, **{k: "1" for k in ["OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"]}}
                env["CUDA_VISIBLE_DEVICES"] = before["uuid"]
                worker = ["--gpu-trial"] if getattr(sys, "frozen", False) else [str(HERE/"gpu_trial.py")]
                proc = subprocess.Popen([str(python), *worker, "--precision", precision,
                                         "--output", str(output)], cwd=HERE, env=env, stdout=log, stderr=log,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
                deadline = time.monotonic()+45
                try:
                    while proc.poll() is None:
                        guard()
                        sample = gpu.probe()
                        if not matches(settings, sample):
                            raise RuntimeError("GPU settings changed during trial")
                        if ai:
                            if output.with_suffix(".active").is_file():
                                temperatures.append(sample["temperature_c"])
                                power = sample.get("power_w")
                                if type(power) in (float, int) and 0 < power < 10000:
                                    watts.append(power)
                        publish({"state": "TUNING", "id": job["id"], "profile": profile,
                                 "offset_mhz": offset, "repeat": repeat+1, "completed_trials": len(trials),
                                 "total_trials": len(plan), "temperature_c": sample["temperature_c"],
                                 "power_limit_w": settings["power_limit_w"], "power_w": sample.get("power_w"),
                                 "elapsed_seconds": time.monotonic()-started})
                        if not 0 < sample["temperature_c"] < 75 or time.monotonic() > deadline or not parent_alive(spec) or (directory/"CANCEL").exists():
                            # This is our own temporary fixture process, never science workers.
                            proc.terminate(); proc.wait(timeout=8)
                            raise RuntimeError("Tuner stopped: GPU >=75 C, timeout, cancellation or dashboard exit")
                        time.sleep(.5 if ai else 1)
                    guard()
                    if apex and (time.monotonic() > deadline or not matches(settings, gpu.probe())):
                        raise RuntimeError("Apex trial expired or settings changed")
                    if proc.returncode != 0 or not output.is_file():
                        raise RuntimeError(f"Trial failed ({proc.returncode}); inspect {prefix.with_suffix('.log')}")
                finally:
                    if proc.poll() is None:
                        proc.terminate(); proc.wait(timeout=8)
                    if ai:
                        output.with_suffix(".active").unlink(missing_ok=True)
            result = json.loads(output.read_text(encoding="utf-8"))
            if result.get("correct") is not True or result["precision"] != precision:
                raise RuntimeError("Synthetic correctness failed")
            trials.append({"offset_mhz": offset, "repeat": repeat, "result": result,
                           "result_sha256": hashlib.sha256(output.read_bytes()).hexdigest()})
            if ai:
                if len(watts) < 10 or not temperatures or max(temperatures) >= 75:
                    raise RuntimeError("AI trial lacks adequate power or temperature evidence")
                if apex:
                    trials[-1].update(fan_percent=100, memory_offset_mhz=0)
                else:
                    trials[-1].update(cap_percent=candidate)
                trials[-1].update(power_limit_w=caps[candidate],
                                  mean_power_w=sum(watts)/len(watts), power_samples=len(watts),
                                  peak_temperature_c=max(temperatures))
        guard()
        if ai:
            chosen, summary = select_apex_candidate(trials, upper) if apex else select_ai_candidate(trials)
            report = {"state": "CANDIDATE_MEASURED" if chosen != candidates[0] else "NO_CONSISTENT_GAIN",
                      "id": job["id"], "profile": profile, "precision": precision,
                      "uuid": before["uuid"], "driver": before["driver"], "trials": trials,
                      "cap_results": summary, "selected_power_w": caps[chosen],
                      "settings": {**stock, "power_limit_w": caps[chosen], "core_offset_mhz": offsets[chosen]},
                      "selected_core_offset_mhz": offsets[chosen], "elapsed_seconds": time.monotonic()-started,
                      "automatically_applied": False, "source_pins": spec["source_pins"],
                      "limits": "Synthetic FP16 prefill and decode only. Long-run model throughput and stability unverified."}
            if apex:
                report.update(kernel_speedup=summary[chosen]["kernel_speedup"], fan_percent_during_trials=100,
                              limits="Combined power and graphics clock trials with 100% GPU fans. Synthetic FP16 timings only. Automatic fan performance and long-run stability unverified.")
            else:
                report["selected_cap_percent"] = chosen
        else:
            baseline = [t["result"]["kernel_seconds_median"] for t in trials if t["offset_mhz"] == 0]
            baseline_median = sorted(baseline)[1]
            medians = {off: sorted(t["result"]["kernel_seconds_median"] for t in trials if t["offset_mhz"] == off)[1] for off in candidates}
            # Require every matched sample to beat serial baseline, not a single lucky trial.
            eligible = [off for off in candidates[1:] if all(
                t["result"]["kernel_seconds_median"] < .99 * baseline[t["repeat"]] for t in trials if t["offset_mhz"] == off)]
            chosen = min(eligible, key=lambda off: (medians[off], off)) if eligible else 0
            report = {"state": "CANDIDATE_MEASURED" if chosen else "NO_CONSISTENT_GAIN", "id": job["id"],
                      "profile": profile, "uuid": before["uuid"], "driver": before["driver"], "precision": precision,
                      "trials": trials, "medians_seconds": medians, "selected_core_offset_mhz": chosen,
                      "kernel_speedup": baseline_median/medians[chosen], "elapsed_seconds": time.monotonic()-started,
                      "settings": {**stock, "core_offset_mhz": chosen}, "scientific_authority_qualified": False,
                      "gaming_stability_qualified": False, "automatically_applied": False,
                      "limits": "Short synthetic kernel result only, not CEC/game/whole-system speedup or long-term stability",
                      "source_pins": spec["source_pins"]}
    finally:
        if changed:
            restore_stock(gpu, stock_cooling, apex=apex)
    guard()
    report["go_cooling"] = go_cooling
    report["stock_restored"] = True
    atomic(directory/f"TUNING_{job['id']}.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(); parser.add_argument("--directory", required=True)
    args = parser.parse_args(argv); directory = Path(args.directory).resolve()
    expected = (Path(os.environ["LOCALAPPDATA"])/"DeusTaskManager"/"GPU").resolve()
    if directory.parent != expected or not directory.name.startswith("session_"):
        raise ValueError("Invalid fixed IPC directory")
    spec = json.loads((directory/"SPEC.json").read_text(encoding="utf-8"))
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise PermissionError("GPU helper requires explicit Windows administrator approval")
    if not re.fullmatch(r"session_[0-9a-f]{32}", directory.name):
        raise ValueError("Unexpected session name")
    if not re.fullmatch(r"GPU-[0-9a-fA-F-]{36}", spec["uuid"]):
        raise ValueError("Invalid device identity")
    if not parent_alive(spec) or not Path(psutil.Process(spec["parent_pid"]).exe()).samefile(sys.executable):
        raise PermissionError("Controller must be started by this running copy")
    if not Path(spec["trial_python"]).samefile(sys.executable):
        raise ValueError("Unrecognized worker")
    spec["trial_python"] = sys.executable
    for name, digest in spec["source_pins"].items():
        if Path(name).name != name or hashlib.sha256((HERE/name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Controller source pin mismatch: {name}")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, True, "Local\\DeusTaskManager_GPU_"+spec["uuid"])
    if not handle or ctypes.get_last_error() == 183:
        raise RuntimeError("Another Deus GPU controller owns this device")
    try:
        gpu = NvidiaGPU(spec["uuid"])
        try:
            def publish(value):
                atomic(directory/"STATUS.json", {**value, "updated_at": time.time(), "pid": os.getpid(),
                                                  "created": psutil.Process().create_time(), "uuid": gpu.uuid})
            serve_controller(gpu, spec, directory, publish)
        finally:
            gpu.close()
    finally:
        kernel.ReleaseMutex(ctypes.c_void_p(handle)); kernel.CloseHandle(ctypes.c_void_p(handle))


def fan_targets(sample, maximum):
    fans = sample["fans"]["values"]
    return bool(fans) and all(
        f["policy"] == 1 and f.get("target_duty", f["duty"]) == 100
        if maximum else f["policy"] == 0 for f in fans)


def set_cooling(gpu, before, maximum):
    """Only fan setters. Never replay clock/power values from an observer sample."""
    if maximum:
        low, high = before["fans"]["limits_percent"]
        if not (0 <= low <= 100 <= high and 0 < before["temperature_c"] < 80):
            raise ValueError("GO requires full fan support and a valid GPU temperature below 80 C")
    count = len(before["fans"]["values"])
    if not count:
        raise ValueError("No GPU fans reported")
    def change(full):
        gpu.set_fans(100 if full else None)
        after = gpu.probe()
        if len(after["fans"]["values"]) != count or not fan_targets(after, full):
            raise RuntimeError("GPU fan policy or target readback mismatch")
        return after
    try:
        after = change(maximum)
    except Exception as error:
        try:
            after = change(False)
        except Exception as restore:
            raise RecoveryRequired("Cannot verify firmware fan restoration") from restore
        return {"state": "FAILED", "error": str(error), "after": after, "firmware_restored": True}
    return {"state": "APPLIED_READBACK_VERIFIED", "before": before, "after": after}


NUMERIC = ("core_offset_mhz", "memory_offset_mhz", "power_limit_w")


def restore_owned(gpu, original, applied):
    """Undo just the settings we changed, subject to fresh ownership evidence."""
    conflicts = []
    for key in NUMERIC:
        if original[key] == applied[key]:
            continue
        try:
            actual = current_settings(gpu.probe())[key]
            if actual == original[key]:
                continue
            if actual != applied[key]:
                conflicts.append(key + " changed outside this session")
                continue
            if key == "power_limit_w":
                gpu.set_power(original[key])
            else:
                gpu.set_offset(key, original[key])
            if current_settings(gpu.probe())[key] != original[key]:
                conflicts.append(key + " restoration readback failed")
        except Exception as exc:
            conflicts.append(key + ": " + str(exc))
    if conflicts:
        raise RecoveryRequired(", ".join(conflicts))


def curve_matches(sample, duty, count):
    fans = sample["fans"]["values"]
    return len(fans) == count and all(f.get("policy")==1 and f.get("target_duty",f.get("duty"))==duty for f in fans)


def write_curve_target(gpu, duty, count):
    gpu.set_fans(duty)
    after = gpu.probe()
    if not curve_matches(after, duty, count):
        raise RuntimeError("Fan curve target not confirmed")
    return after


def serve_controller(gpu, spec, directory, publish):
    from gpu_policy import curve_duty
    curve, target, fan_count = None, None, 0
    changed_at = 0.0
    original, owned = None, None
    touched_fans, manual_deadline, seen = False, None, set()
    go = False
    emit = publish
    def publish(value):
        emit({**value, "fan_curve":curve, "curve_target":target, "go_cooling": go, "manual_lease_expires": manual_deadline})
    def overclock_cooling(sample):
        """Verify full fan takeover before any overclock or preparation writes."""
        nonlocal curve, target, fan_count, go, touched_fans, manual_deadline
        result = set_cooling(gpu, sample, True)
        # set_cooling either verifies 100%, or verifies its rollback to Auto.
        # Neither outcome may retain a previous curve/lease in the controller.
        curve = target = None
        fan_count = 0
        manual_deadline = None
        go = touched_fans = result["state"] == "APPLIED_READBACK_VERIFIED"
        if not go:
            raise RuntimeError("Overclock stopped: 100% GPU fan control was not verified. " + result.get("error", ""))
        return result["after"]
    needs_recovery, failure = False, None
    # A measured pair is usable only for the very next command in this controller.
    candidate, upper_stock, last_id = None, None, None
    if spec.get("reconcile"):
        needs_recovery = True
        publish({"state":"RECOVERY_REQUIRED", "no_settings_applied":True,
                 "error":"An earlier write session did not close. Check live settings and explicitly reset to stock."})
    else:
        publish({"state": "READY", "elevated": True, "no_settings_applied": True})
    try:
        while parent_alive(spec) and not (directory/"STOP").exists():
            sample = gpu.probe()
            if spec.get("uuid") and sample.get("uuid") != spec["uuid"]:
                # Never replay a previous device's settings against a different GPU.
                owned = upper_stock = None
                needs_recovery, touched_fans = True, False
                raise RecoveryRequired("The selected GPU is no longer present")
            conflict = (upper_stock or touched_fans or owned) and competing_controller()
            if owned and not upper_stock and (conflict or not 0 < sample["temperature_c"] < 75):
                restore_owned(gpu, original, owned)
                original = owned = None
                publish({"state": "BASELINE_RESTORED", "id": last_id,
                         "reason": "Competing controller or thermal guard"})
            unsafe = not 0 < sample["temperature_c"] < 80
            lost = go and not fan_targets(sample, True)
            if upper_stock and (not 0 < sample["temperature_c"] < 75 or conflict or lost):
                go = go and not (unsafe or conflict or lost)
                restored = with_cooling(upper_stock, go)
                restore_stock(gpu, restored, apex=True)
                upper_stock, touched_fans, manual_deadline = None, go, None
                original = owned = None
                publish({"state": "APPLIED_READBACK_VERIFIED", "id": last_id, "stock_restored": True,
                         "settings": restored,
                         "reason": "Apex guard restored stock clocks and power"})
                continue
            if curve is not None and not (unsafe or conflict or time.time() >= manual_deadline):
                # A lease cannot be renewed by the sampler. A competing policy,
                # missing fan or failed readback returns all fans to firmware.
                try:
                    if not curve_matches(sample,target,fan_count):
                        raise RuntimeError("Fan policy changed")
                    demand = curve_duty(curve,sample)
                    if demand>target or (demand<target and time.monotonic()-changed_at>=5):
                        sample = write_curve_target(gpu,demand,fan_count)
                        target, changed_at = demand, time.monotonic()
                except (OSError, ValueError, RuntimeError, TypeError, KeyError):
                    lost = True
            if touched_fans and (unsafe or lost or conflict or manual_deadline and time.time() >= manual_deadline):
                gpu.set_fans(None)
                if not fan_targets(gpu.probe(), False):
                    raise RecoveryRequired("Firmware fan readback mismatch")
                go = touched_fans = False
                curve = target = None
                manual_deadline = None
                publish({"state": "FIRMWARE_FANS_RESTORED", "id": last_id,
                         "reason": "Temperature guard" if unsafe else "Lost fan control" if lost else
                                   "Controller conflict" if conflict else "15-minute manual lease expired"})
            request = directory/"REQUEST.json"
            if request.exists() and not (directory/"STOP").exists():
                job = json.loads(request.read_text(encoding="utf-8"))
                if not isinstance(job.get("id"), str) or not re.fullmatch(r"[0-9a-f]{32}", job["id"]):
                    raise ValueError("Invalid deterministic command identifier")
                if job.get("id") not in seen:
                    seen.add(job.get("id"))
                    last_id = job["id"]
                    measured, candidate = candidate, None
                    if len(seen) > 500:
                        raise RuntimeError("Control session command budget exhausted")
                    try:
                        if job.get("token") != spec["token"] or abs(time.time()-job.get("at", 0)) > 20:
                            raise ValueError("Stale or unauthorized controller command")
                        if set(job)-{"id", "token", "at", "action", "settings", "profile", "acknowledge_risk", "acknowledge_upper_power", "prepare_stock"}:
                            raise ValueError("Unsupported command fields")
                        prepare_stock = job.get("prepare_stock", False)
                        if not isinstance(prepare_stock, bool):
                            raise ValueError("prepare_stock must be a boolean")
                        if job.get("acknowledge_risk") is not True:
                            raise ValueError("Explicit risk acknowledgment required")
                        if competing_controller():
                            raise ValueError("Another GPU controller is running; no competing writes")
                        action = job.get("action")
                        if "prepare_stock" in job and action != "tune":
                            raise ValueError("prepare_stock is only valid with action='tune'")
                        if needs_recovery and action != "reset":
                            raise RecoveryRequired("Uncertain prior settings; only explicit stock reset admitted")
                        if action not in {"fan_max","fan_auto","reset","preset","apply","tune","fan_curve"}:
                            raise ValueError("Unknown controller action")
                        atomic(directory/f"BEFORE_{last_id}.json", {"action": action, "sample": sample})
                        oc_tune = action == "tune" and canonical_profile(job.get("profile")) in set(OWNER_WORKLOADS) - {AI}
                        if curve is not None and action not in {"fan_auto", "fan_max", "reset", "fan_curve"} and not (action == "tune" and (prepare_stock or oc_tune)):
                            raise ValueError("Return GPU fans to Auto before changing clocks or starting a test")
                        if action=="fan_curve":
                            if set(job)!={"id","token","at","action","settings","acknowledge_risk"}:
                                raise ValueError("Unexpected curve arguments")
                            if go or owned or upper_stock or (not curve and not fan_targets(sample,False)):
                                raise ValueError("Return to firmware fans and finish clock changes before using a curve")
                            draft=job["settings"]
                            requested=curve_duty(draft, sample)
                            count=len(sample["fans"]["values"])
                            publish({"state":"PREPARED","id":last_id})
                            touched_fans=True
                            try:
                                after=write_curve_target(gpu,requested,count)
                            except Exception as ex:
                                curve=target=manual_deadline=None
                                try:
                                    gpu.set_fans(None)
                                    if not fan_targets(gpu.probe(),False):
                                        raise RuntimeError("No Auto readback")
                                    touched_fans=False
                                except Exception as recovery:
                                    raise RecoveryRequired("Check GPU fan restoration") from recovery
                                raise RuntimeError("Curve failed. Firmware restored") from ex
                            curve,target,fan_count = draft,requested,count
                            changed_at=time.monotonic()
                            manual_deadline=time.time()+900
                            receipt={"state":"APPLIED_READBACK_VERIFIED", "id":last_id, "after":after,
                                     "fan_curve":curve,"curve_target":target}
                            atomic(directory/f"RECEIPT_{last_id}.json",receipt)
                            publish(receipt)
                            continue
                        if action in {"fan_max", "fan_auto"}:
                            if set(job) != {"id", "token", "at", "action", "acknowledge_risk"}:
                                raise ValueError("Fan-only commands accept no other settings")
                            publish({"state": "PREPARED", "id": last_id})
                            result = set_cooling(gpu, sample, action == "fan_max")
                            curve = target = None
                            go = touched_fans = action == "fan_max" and result["state"] == "APPLIED_READBACK_VERIFIED"
                            manual_deadline = None
                            atomic(directory/f"RECEIPT_{last_id}.json", {**result, "go_cooling": go})
                            publish({**result, "id": last_id})
                            continue
                        if action == "reset":
                            settings = settings_for_preset("Stock", sample)
                        elif action == "preset":
                            settings = settings_for_preset(job.get("profile"), sample)
                        elif action == "apply":
                            settings = job.get("settings")
                        elif action == "tune":
                            if oc_tune:
                                # Check Apex authority before the fan-only write. The
                                # trial runner repeats its complete admission checks.
                                apex_authority(job, sample)
                                publish({"state": "PREPARED", "id": last_id, "phase": "COOLING"})
                                sample = overclock_cooling(sample)
                            if prepare_stock:
                                target_go = False if curve is not None else go
                                target_stock = with_cooling(settings_for_preset("Stock", sample), target_go)
                                if not matches(target_stock, sample):
                                    publish({"state": "PREPARED", "id": job["id"], "requested": target_stock, "before": sample})
                                    prep = apply_transaction(gpu, target_stock)
                                    if prep["state"] != "APPLIED_READBACK_VERIFIED":
                                        if prep.get("rollback", {}).get("state") != "ROLLED_BACK":
                                            needs_recovery = True
                                            raise RecoveryRequired("Failed to prepare Stock before tuning: " + prep.get("error", "readback mismatch"))
                                        raise RuntimeError("Failed to prepare Stock before tuning: " + prep.get("error", "readback mismatch"))
                                if curve is not None:
                                    curve = target = None
                                    fan_count = 0
                                    go = touched_fans = False
                                    manual_deadline = None
                                original = owned = upper_stock = None
                                touched_fans = go
                                if not go:
                                    manual_deadline = None
                            publish({"state": "TUNING", "id": job["id"]})
                            result = tune(gpu, spec, directory, job, publish, go_cooling=go)
                            publish(result)
                            if result["profile"] == APEX and result["state"] == "CANDIDATE_MEASURED":
                                candidate = result
                            time.sleep(.2); continue
                        else:
                            raise ValueError("Unsupported GPU action")
                        upper_w = apex_authority(job, sample, measured)
                        if go and action != "reset":
                            validate_settings(settings, sample, apex_w=upper_w)
                            if settings.get("fan_percent", 100) != 100:
                                raise ValueError("Turn off GO before setting a lower manual duty")
                            settings = with_cooling(settings, True)
                        if action != "reset" and not 0 < sample["temperature_c"] < 75:
                            raise ValueError("GPU already >=75 C; only stock reset admitted")
                        if action == "apply":
                            validated = validate_settings(settings, sample, apex_w=upper_w)
                            if validated["core_offset_mhz"] > 0 or validated["memory_offset_mhz"] > 0:
                                publish({"state": "PREPARED", "id": last_id, "phase": "COOLING"})
                                sample = overclock_cooling(sample)
                                settings = with_cooling(validated, True)
                        publish({"state": "PREPARED", "id": job["id"], "requested": settings, "before": sample})
                        if action != "reset":
                            previous = current_settings(sample)
                            if owned and any(previous[k] != owned[k] for k in NUMERIC):
                                raise RecoveryRequired("GPU changed outside this session. Check the current settings.")
                        if upper_w:
                            upper_stock = settings_for_preset("Stock", sample)
                        result = apply_transaction(gpu, settings, apex_w=upper_w)
                        if upper_w and result["state"] != "APPLIED_READBACK_VERIFIED":
                            restore_stock(gpu, with_cooling(upper_stock, go), apex=True)
                            upper_stock = None
                        if result["state"] == "FAILED" and result.get("rollback", {}).get("state") != "ROLLED_BACK":
                            result["state"] = "RECOVERY_REQUIRED"
                            needs_recovery = True
                        if result["state"] == "APPLIED_READBACK_VERIFIED":
                            needs_recovery = False
                            if action == "reset":
                                curve = target = None
                                original = owned = None
                            else:
                                original = original or previous
                                owned = dict(settings)
                                if all(original[k] == owned[k] for k in NUMERIC):
                                    original = owned = None
                            if not upper_w:
                                upper_stock = None
                            touched_fans = settings["fan_mode"] == "manual"
                            go = go and touched_fans
                            manual_deadline = time.time()+900 if touched_fans and not go else None
                        atomic(directory/f"RECEIPT_{job['id']}.json", result)
                        publish({**result, "id": job["id"], "manual_lease_expires": manual_deadline})
                    except Exception as error:
                        if isinstance(error, RecoveryRequired):
                            needs_recovery = True
                        publish({"state": "RECOVERY_REQUIRED" if needs_recovery else "FAILED", "id": job.get("id"), "error": str(error)})
            time.sleep(1)
    except Exception as error:
        failure = str(error)
        publish({"state": "CONTROLLER_FAILED", "error": str(error)})
        raise
    finally:
        try:
            if upper_stock:
                restore_stock(gpu, upper_stock, apex=True)
            else:
                try:
                    if owned:
                        restore_owned(gpu, original, owned)
                finally:
                    if touched_fans:
                        gpu.set_fans(None)
                        if not fan_targets(gpu.probe(), False):
                            raise RecoveryRequired("Cannot verify firmware fan restoration")
            if needs_recovery:
                raise RecoveryRequired("Check the last controller receipt")
            atomic(directory/"CLOSED.json", {"id": last_id, "numeric_restored": bool(owned or upper_stock),
                                             "firmware_fans_restored": bool(touched_fans or upper_stock)})
        except Exception as error:
            publish({"state": "RECOVERY_REQUIRED", "final": True, "error": str(error)})
            raise
        curve = target = None
        go, manual_deadline = False, None
        publish({"state": "CONTROLLER_FAILED" if failure else "STOPPED", "error": failure,
                 "firmware_fan_restoration_attempted": touched_fans,
                 "stock_restored": True if upper_stock else None})


if __name__ == "__main__":
    main()
