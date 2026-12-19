"""Allowlisted ASUS fan presets. No raw hardware, science, or automatic control."""
from __future__ import annotations

import ctypes
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

PRESETS = {"Regular": "2", "Turbo": "1", "Full Blast": "0"}
IN_FLIGHT = {"WAITING_FOR_WINDOWS", "UNCERTAIN", "RECOVERY_REQUIRED"}


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def read_store(path):
    """Vendor's saved curve readback, NOT measured RPM or live preset identity."""
    try:
        source = Path(path)
        stat = source.stat()
        if stat.st_size > 256_000:
            raise ValueError("ASUS state exceeds expected size")
        raw = source.read_bytes()
        root = ET.fromstring(raw)
        fans = []
        for fan in root.findall("fan"):
            points = [{"temperature_c": int(p.findtext("x")), "duty_raw": int(p.findtext("y"))}
                      for p in fan.findall("curvedata/point")]
            if not points or any(not 0 <= p["duty_raw"] <= 255 for p in points):
                raise ValueError("Incomplete or invalid fan curves")
            fans.append({"fan_id": fan.get("key"), "points": points})
        if not fans:
            raise ValueError("No ASUS fan curves found")
        return {"available": True, "source": str(source), "mtime_ns": stat.st_mtime_ns,
                "sha256": hashlib.sha256(raw).hexdigest(), "fans": fans,
                "all_curves_full_duty": all(p["duty_raw"] == 255 for f in fans for p in f["points"]),
                "note": "Saved ASUS curves only. Not live RPM, cooling effectiveness, or an exposed preset identifier."}
    except (OSError, ValueError, ET.ParseError) as error:
        return {"available": False, "error": str(error)}


def save_atomic(path, value):
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


class FanController:
    def __init__(self, config, directory, executor=None):
        self.config = config
        self.directory = Path(directory)
        self.lock = threading.Lock()
        self.token = secrets.token_urlsafe(32)
        self.executor = executor or self.execute_vendor
        self.receipt = self.directory / "FAN_LAST_REQUEST.json"
        self.guard = self.directory / "FAN_COMMAND.lock"
        self.job = None
        if self.receipt.exists():
            try:
                self.job = json.loads(self.receipt.read_text(encoding="utf-8"))
                if self.job.get("state") in IN_FLIGHT:
                    self.job = dict(self.job, state="RECOVERY_REQUIRED", error="Previous fan request has an uncertain outcome. No automatic retry.")
            except (OSError, ValueError):
                self.job = {"state": "RECOVERY_REQUIRED", "error": "Fan request receipt is unreadable; no commands allowed."}

    def check_pins(self):
        if self.config.get("disabled"):
            raise RuntimeError(self.config["disabled"])
        for filename, expected in self.config["pins"].items():
            if hashlib.sha256(Path(filename).read_bytes()).hexdigest() != expected:
                raise RuntimeError("ASUS software changed; fan control requires requalification")

    def snapshot(self, include_token=False):
        with self.lock:
            job = dict(self.job) if self.job else None
        try:
            self.check_pins()
            capability = {"available": True, "error": None}
        except (OSError, RuntimeError) as error:
            capability = {"available": False, "error": str(error)}
        result = {**capability, "presets": list(PRESETS), "last_request": job,
                  "curve_readback": read_store(self.config["store"]),
                  "automatic_control": False, "elevation": "Only ASUS FanProfile.exe; user may need to approve Windows prompt",
                  "live_preset_identity_available": False}
        if include_token:
            result["request_token"] = self.token
        return result

    def request(self, preset):
        if not isinstance(preset, str) or preset not in PRESETS:
            raise ValueError("Only Regular, Turbo and Full Blast are permitted")
        self.check_pins()
        with self.lock:
            if self.job and self.job.get("state") in IN_FLIGHT:
                raise RuntimeError("A fan request is pending or uncertain; no overlapping command")
            try:
                guard = os.open(self.guard, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            except FileExistsError:
                raise RuntimeError("Fan control is locked by an active/uncertain request. No automatic retry.") from None
            self.job = {"id": secrets.token_hex(12), "requested_preset": preset,
                        "vendor_mode": PRESETS[preset], "state": "WAITING_FOR_WINDOWS", "requested_at": now()}
            with os.fdopen(guard, "w", encoding="utf-8") as stream:
                json.dump(self.job, stream)
                stream.flush()
                os.fsync(stream.fileno())
            # Persist intent BEFORE touching ASUS, and preserve append-only receipts.
            save_atomic(self.receipt, self.job)
            save_atomic(self.directory / ("FAN_REQUEST_" + self.job["id"] + ".json"), self.job)
            thread = threading.Thread(target=self.complete, args=(dict(self.job),), daemon=True)
            thread.start()
            return dict(self.job)

    def execute_vendor(self, mode):
        if mode not in PRESETS.values():
            raise ValueError("Invalid vendor mode")
        # A system-wide mutex prevents parallel monitor instances invoking ASUS.
        if os.name != "nt":
            raise RuntimeError("ASUS fan control requires Windows")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.ReleaseMutex.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.CreateMutexW(None, False, "Local\\CECMonitorASUSFanPreset")
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        acquired = False
        try:
            wait = kernel.WaitForSingleObject(handle, 0)
            if wait != 0:  # Abandoned mutex also requires reconciliation, not blind retry.
                if wait == 0x80:
                    acquired = True
                return {"status": "UNCERTAIN", "error": "Another fan command is active or abandoned; no command sent."}
            acquired = True
            self.check_pins()
            powershell = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            environment = dict(os.environ)
            # The calling application may use PS7. Its inherited module path is incompatible
            # with Windows PowerShell 5.1. Use only that child's inbox modules;
            # never change machine/user environment or scientific processes.
            environment["PSModulePath"] = str(powershell.parent / "Modules")
            output = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command",
                                     vendor_command(mode)],
                                    capture_output=True, text=True, timeout=90,
                                    creationflags=subprocess.CREATE_NO_WINDOW, cwd=self.directory, env=environment)
            if output.returncode:
                return {"status": "ERROR", "error": output.stderr.strip()[:2000] or "ASUS launch failed"}
            return json.loads(output.stdout)
        except subprocess.TimeoutExpired:
            return {"status": "UNCERTAIN", "error": "Elevation/ASUS command timed out. No automatic retry; helper may still be active."}
        finally:
            if acquired:
                kernel.ReleaseMutex(handle)
            kernel.CloseHandle(handle)

    def complete(self, job):
        before = read_store(self.config["store"])
        try:
            self.check_pins()
            outcome = self.executor(PRESETS[job["requested_preset"]])
            job["vendor_result"] = outcome
            state = outcome.get("status")
            if state == "EXITED" and outcome.get("exit_code") == 0:
                after = read_store(self.config["store"])
                # ASUS can rewrite the same curve. Do not require different content,
                # but DO require a fresh successful state file following the command.
                for _ in range(8):
                    if after.get("available") and after.get("mtime_ns", 0) > before.get("mtime_ns", 0):
                        break
                    time.sleep(0.25)
                    after = read_store(self.config["store"])
                job["readback"] = after
                fresh = before.get("available") and after.get("available") and after["mtime_ns"] > before["mtime_ns"]
                if fresh and job["requested_preset"] == "Full Blast" and after["all_curves_full_duty"]:
                    job["state"] = "FULL_DUTY_READBACK_CONFIRMED"
                elif fresh:
                    job["state"] = "COMMAND_ACCEPTED_CURVES_READ_BACK"
                else:
                    job["state"] = "COMMAND_EXITED_READBACK_UNCONFIRMED"
            elif state == "UNCERTAIN":
                job["state"] = "UNCERTAIN"
                job["error"] = outcome.get("error")
            else:
                job["state"] = "CANCELLED" if state == "CANCELLED" else "FAILED"
                job["error"] = outcome.get("error") or "ASUS helper failed; exit " + str(outcome.get("exit_code"))
        except Exception as error:
            # Unexpected executor/readback errors cannot prove no hardware change.
            job["state"] = "UNCERTAIN"
            job["error"] = str(error)
        job["completed_at"] = now()
        with self.lock:
            try:
                save_atomic(self.directory / ("FAN_RESULT_" + job["id"] + ".json"), job)
                save_atomic(self.receipt, job)
                self.job = job
                if job["state"] not in IN_FLIGHT:
                    self.guard.unlink(missing_ok=True)
            except Exception as error:
                self.job = dict(job, state="UNCERTAIN", error="Fan command outcome could not be durably recorded: " + str(error))


def vendor_command(mode):
    if mode not in PRESETS.values():
        raise ValueError("Unsupported mode")
    return "$Mode='" + mode + "'\n" + r"""$ErrorActionPreference = 'Stop'
# Elevate only ASUS's installed, signed native helper, not the HTTP monitor.
# Python validates content pins before invoking this fixed script. Never accept a path.
$vendorFanHelper = Join-Path $env:ProgramFiles 'ASUS\Armoury Crate Service\MB_Home\FanProfile.exe'
$vendorSignature = Get-AuthenticodeSignature -LiteralPath $vendorFanHelper
if ($vendorSignature.Status -ne 'Valid' -or $vendorSignature.SignerCertificate.Subject -notlike 'CN=ASUSTeK Computer Inc.,*') {
    throw 'ASUS helper signature is not valid; fan command refused'
}
try {
    $vendorFanProcess = Start-Process -FilePath $vendorFanHelper -ArgumentList '--mode',$Mode -WorkingDirectory (Split-Path -LiteralPath $vendorFanHelper) -Verb RunAs -WindowStyle Hidden -PassThru
    $vendorFanPid = $vendorFanProcess.Id
    if (-not $vendorFanProcess.WaitForExit(45000)) {
        @{status='UNCERTAIN';pid=$vendorFanPid;error='ASUS helper did not exit in 45 seconds. No retry or termination performed.'} | ConvertTo-Json -Compress
        exit 0
    }
    $vendorFanProcess.Refresh()
    @{status='EXITED';pid=$vendorFanPid;exit_code=$vendorFanProcess.ExitCode} | ConvertTo-Json -Compress
} catch {
    # Cancellation means no elevation consent, not a successful fan command.
    if ($_.Exception.NativeErrorCode -eq 1223 -or $_.Exception.InnerException.NativeErrorCode -eq 1223) {
        @{status='CANCELLED';error='Windows administrator prompt was cancelled.'} | ConvertTo-Json -Compress
    } else {
        @{status='ERROR';error=$_.Exception.Message} | ConvertTo-Json -Compress
    }
}
"""
