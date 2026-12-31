"""Standalone loopback host for the BS Task Manager portable build.

No owner-specific observer, model, credential, scheduled task or control
dependency. Ancilla v2 (local PC AI / voice / combat roar) is wired in with
the exact loopback Host + exact Origin + per-process X-Deus-Ancilla-Token
(secrets.compare_digest) enforcement used by the installed app, and every
asset (skull icon, combat roar WAV, voice daemon script, ancilla engine +
model) resolves relative to PyInstaller's sys._MEIPASS / _internal bundle.
"""
from __future__ import annotations
import argparse
import ctypes
import datetime as dt
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time

from portable_gpu import PortableTelemetry
from gpu_control import GPUControl
from gpu_automation import GPUAutomation
from boards import board_fans
from platform_review import Review
from startup_apps import StartupApps
from manager_views import sessions
from ai_history import History
from system_metrics import SystemMetrics, read_ai_activity
from ancilla_workstation import WorkstationManager

APPLICATION_ID = "DEUS_TASK_MANAGER_PORTABLE"
BUILD_ID = "DEUS_TM_0142_20261231"
VERSION = "0.14.2"
HERE = Path(__file__).resolve().parent
ASSETS = {"index.html": "text/html; charset=utf-8",
          "suite.js": "text/javascript; charset=utf-8",
          "suite.css": "text/css; charset=utf-8",
          "portable_ui.js": "text/javascript; charset=utf-8"}
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'")
DEFAULT_CONFIG = {"telemetry_seconds": 1, "history_points": 65,
                  "gpu_poll_seconds": 2, "sensor_poll_seconds": 5}


def bundle_root():
    """PyInstaller onedir bundle (_internal); plain-package checkout otherwise."""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else HERE


BASE = bundle_root()
ICON_RELS = ("ancilla_bin/bs_task_manager.ico",)
ROAR_RELS = ("ancilla_bin/brainslayer_roar.wav", "brainslayer_roar.wav")


def _first_existing(rels):
    for rel in rels:
        candidate = BASE / rel
        if candidate.is_file():
            return candidate
    return None


def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _asset_dir():
    if (HERE / "index.html").is_file():
        return HERE
    if (HERE.parent / "index.html").is_file():
        return HERE.parent
    return HERE


def asset_hashes():
    root = _asset_dir()
    return {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in ASSETS}


def default_data_dir():
    home = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else HERE
    return home / "data"


class _RuntimeObserver:
    """Read-only telemetry adapter for Ancilla FlightRecorder, Autopilot & diagnostics."""

    def __init__(self, telemetry, system):
        self._telemetry = telemetry
        self._system = system

    def snapshot(self):
        return {
            "hardware": self._telemetry.snapshot(),
            "system": self._system.snapshot(),
        }


def build_ancilla(gpu, fans, observer=None):
    """Graceful Ancilla v2 wiring: never raises, never claims unavailable assets."""
    try:
        import ancilla_service
        if getattr(sys, "frozen", False):
            # Frozen pure-python modules live inside the bundle archive; point the
            # service's asset base at the real _internal directory instead.
            ancilla_service.HERE = BASE
        exe = _first_existing(("ancilla_bin/deus_ancilla.exe", "deus_ancilla.exe"))
        model = _first_existing(("ancilla_v1.deus",))
        if exe is None or model is None:
            return None, {"available": False,
                          "reason": "Ancilla engine or model asset is not bundled."}
        service = ancilla_service.AncillaService(observer=observer, gpu=gpu, fans=fans,
                                                 exe_path=exe, model_path=model)
        return service, None
    except Exception as error:  # pragma: no cover - defensive by design
        return None, {"available": False, "reason": f"Ancilla service unavailable: {type(error).__name__}"}


class Runtime:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        # The validated file feed is inexpensive. Keep it well inside the five-second
        # freshness limit without increasing the WMI query rate.
        config = dict(DEFAULT_CONFIG)
        if os.environ.get("BS_TM_CPU_SENSOR_DIR"):
            config["sensor_poll_seconds"] = 1
        self.telemetry = PortableTelemetry(config)
        self.system = SystemMetrics()
        self.app_token = secrets.token_urlsafe(32)
        self.asset_pins = asset_hashes()
        self.started_at = stamp()
        self.gpu = GPUControl()
        self.review = Review(self.data_dir)
        self.startup = StartupApps()
        self.ai_history = History()
        self.fans = board_fans(self.data_dir)
        self.observer = _RuntimeObserver(self.telemetry, self.system)
        self.ancilla, self.ancilla_note = build_ancilla(self.gpu, self.fans, observer=self.observer)
        self.control_command_lock = threading.RLock()
        self.tuner = GPUAutomation(self.gpu, self.ancilla, self.fans)
        if self.ancilla is not None:
            self.ancilla.automation_busy = self.tuner.blocks_ancilla
            self.ancilla.automation_command_lock = self.control_command_lock
        self.workstation = WorkstationManager(
            data_dir=self.data_dir,
            observer=self.observer,
            gpu_control=self.gpu,
            ancilla=self.ancilla,
        )

    def read_ai_activity_merged(self):
        local = read_ai_activity()
        if local.get("available"):
            return local
        try:
            return self.workstation.ai_activity_compat()
        except Exception:
            return local

    def start(self):
        self.telemetry.start()
        self.gpu.start()
        self.system.start()
        self.ai_history.start(self.read_ai_activity_merged)
        self.workstation.start_background_probes()

    def stop(self):
        self.ai_history.stop.set()
        try:
            self.tuner.close()
        except (OSError, RuntimeError):
            # Failure releasing one auxiliary must not skip primary cleanup.
            pass
        if self.ancilla is not None:
            try:
                self.ancilla.stop()
            except Exception:
                pass
        if not self.gpu.stop.is_set():
            self.gpu.close()
        self.telemetry.stop.set()
        self.system.stop.set()
        deadline = time.monotonic() + 30
        for thread in list(threading.enumerate()):
            if thread is threading.current_thread():
                continue
            if thread.name.startswith(("CEC-passive-", "Deus-system-")):
                thread.join(max(0, deadline - time.monotonic()))

    def health(self):
        h = self.telemetry.snapshot()
        ready = type(h.get("cpu_active_percent")) in (int, float)
        return {"application_id": APPLICATION_ID, "build_id": BUILD_ID, "version": VERSION,
                "portable": True,
                "phase": "READY" if ready else "COLLECTING",
                "pid": os.getpid(), "executable": str(Path(sys.executable).resolve()),
                "data_dir": str(self.data_dir), "started_at": self.started_at,
                "asset_hashes": self.asset_pins, "app_token": self.app_token,
                "controls_available": self.gpu.snapshot()["sample"].get("available", False) or self.fans.snapshot()["available"], "work_integrations_configured": False,
                "user_fan_control": self.fans.snapshot()["available"], "ancilla_available": self.ancilla is not None,
                "workstation_available": True, "active_profile": self.workstation.active_profile,
                "architecture": "Windows x64",
                "cpu_temperature": "Requires an existing readable hardware-sensor provider"}

    def snapshot(self):
        hardware = self.telemetry.snapshot()
        system = self.system.snapshot()
        at = stamp()
        # Compatibility shell for the retained UI's historical evidence view.
        # All scientific/integration state is explicitly not configured, not zero completion.
        return {"application_id": APPLICATION_ID, "application_name": "BS Task Manager",
                "portable": {"build_id": BUILD_ID, "version": VERSION, "data_dir": str(self.data_dir),
                             "work_integrations_configured": False,
                             "hardware_controls_configured": True},
                "sampled_at": at, "hardware": hardware, "system": system,
                "gpu_control": self.gpu.snapshot(),
                "coverage": {"missing_products": None, "products_complete": None,
                             "output_channels_complete": None, "multiplicity_frames_complete": None},
                "campaign_state": "NOT_CONFIGURED", "replay_ok": False, "checkpoint": None,
                "resources": {"aggregate_RSS_bytes": None}, "workers": [], "completed_workers": [],
                "coordinator": {"pid": None, "alive": False}, "process_times": [],
                "science": {"sampled_at": None, "jobs": [],
                            "registry_error": "No scientific work sources are configured on this computer."},
                "closure_audit": {"verified": False}, "manifest": None,
                "worst_intertwining": None, "worst_orthogonality": None,
                "backend_note": "Portable hardware monitoring; no scientific evidence sources configured.",
                "run_path": None, "checkpoint_age_seconds": None, "warnings": [],
                "evidence_collection_error": None, "fan_profiles": self.fans.snapshot(), "fan_control": "ASUS_PRESETS" if self.fans.snapshot()["available"] else "UNAVAILABLE"}


class Server(ThreadingHTTPServer):
    # The dashboard fetches its assets, telemetry and status in parallel.
    # Keep room for a new page while the first inventory sample is running.
    request_queue_size = 64
    daemon_threads = True
    allow_reuse_address = False


def handler_for(runtime, port):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    ancilla = getattr(runtime, "ancilla", None)
    workstation = getattr(runtime, "workstation", None)
    tuner = getattr(runtime, "tuner", None)
    control_command_lock = getattr(runtime, "control_command_lock", threading.RLock())
    asset_root = _asset_dir()

    def ancilla_token_ok(handler):
        return ancilla is not None and secrets.compare_digest(handler.headers.get("X-Deus-Ancilla-Token", ""), ancilla.token)

    def workstation_token_ok(handler):
        if workstation is None:
            return False
        supplied = handler.headers.get("X-Deus-Workstation-Token", "")
        return secrets.compare_digest(supplied, workstation.token)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "BSTaskManagerPortable"

        def log_message(self, *_args):
            pass

        def _reply(self, status, content, content_type="application/json; charset=utf-8",
                   extra_headers=None):
            if not isinstance(content, bytes):
                content = json.dumps(content, allow_nan=False, ensure_ascii=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy", "microphone=(), camera=(), geolocation=()")
            for key, value in (extra_headers or {}).items():
                self.send_header(key, value)
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            if self.command != "HEAD":
                try:
                    self.wfile.write(content)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

        def _local_host(self):
            return self.headers.get("Host") in allowed_hosts

        def _ancilla_missing(self):
            if ancilla is None:
                self._reply(503, {"error": "Ancilla service is not configured",
                                  "detail": runtime.ancilla_note})
                return True
            return False

        def do_GET(self):
            if not self._local_host():
                self._reply(403, {"error": "Loopback Host required"})
                return
            route = self.path.split("?", 1)[0]
            if route in {"/", "/index.html"}:
                body = (asset_root / "index.html").read_bytes()
                self._reply(200, body, ASSETS["index.html"],
                            {"Content-Security-Policy": CSP})
                return
            if route in {"/favicon.ico", "/bs_task_manager.ico"}:
                icon = _first_existing(ICON_RELS)
                if icon is None:
                    self._reply(404, {"error": "icon asset not bundled"})
                else:
                    self._reply(200, icon.read_bytes(), "image/x-icon")
                return
            if route == "/brainslayer_roar.wav":
                wav = _first_existing(ROAR_RELS)
                if wav is None:
                    self._reply(404, {"error": "roar asset not bundled"})
                else:
                    self._reply(200, wav.read_bytes(), "audio/wav")
                return
            if route.startswith("/") and route[1:] in ASSETS:
                name = route[1:]
                self._reply(200, (asset_root / name).read_bytes(), ASSETS[name])
            elif route == "/api/health":
                self._reply(200, runtime.health())
            elif route == "/api/status":
                self._reply(200, runtime.snapshot())
            elif route.startswith("/api/ai/history/"):
                result = runtime.ai_history.series(route.rsplit("/", 1)[1] if route.count("/") == 4 else "")
                self._reply(400 if "error" in result else 200, result)
            elif route == "/api/ai/activity":
                self._reply(200, runtime.read_ai_activity_merged())
                return
            elif route == "/api/workstation/status":
                if workstation is None:
                    self._reply(503, {"error": "Workstation manager unavailable"})
                else:
                    self._reply(200, workstation.snapshot(include_token=True))
                return
            elif route == "/api/workstation/profiles":
                if workstation is None:
                    self._reply(503, {"error": "Workstation manager unavailable"})
                else:
                    self._reply(200, workstation.profiles_snapshot())
                return
            elif route == "/api/workstation/journal":
                if workstation is None:
                    self._reply(503, {"error": "Workstation manager unavailable"})
                else:
                    self._reply(200, workstation.journal_snapshot())
                return
            elif route == "/api/workstation/anomalies":
                if workstation is None:
                    self._reply(503, {"error": "Workstation manager unavailable"})
                else:
                    self._reply(200, workstation.anomalies_snapshot())
                return
            elif route == "/api/workstation/vision":
                if workstation is None:
                    self._reply(503, {"error": "Workstation manager unavailable"})
                else:
                    self._reply(200, workstation.vision_snapshot())
                return
            elif route == "/api/app-history":
                self._reply(200, runtime.system.apps.snapshot())
            elif route == "/api/users":
                try:
                    users = sessions()
                except (OSError, ValueError, AttributeError):
                    users = None
                self._reply(200, {"items": users})
            elif route == "/api/startup":
                self._reply(200, runtime.startup.snapshot())
            elif route == "/api/platform":
                inventory = runtime.system.snapshot().get("hardware_inventory") or {}
                self._reply(200, runtime.review.snapshot(inventory))
            elif route == "/api/gpu":
                self._reply(200, runtime.gpu.snapshot(include_token=True))
            elif route == "/api/tuner":
                if tuner is None:
                    self._reply(503, {"error": "Automatic GPU tuning is unavailable"})
                else:
                    self._reply(200, tuner.snapshot(include_token=True))
            elif route == "/api/fans":
                self._reply(200, runtime.fans.snapshot(include_token=True))
            elif route == "/api/ancilla/status":
                # Loopback-only snapshot; include_token=True hands the local UI
                # its per-process X-Deus-Ancilla-Token CSRF credential.
                if self._ancilla_missing():
                    return
                self._reply(200, ancilla.snapshot(include_token=True))
            elif route.startswith("/api/ancilla/xray"):
                # On-demand single-process X-Ray: loopback Host (checked above) +
                # CSRF token header + strict integer PID validation.
                if self._ancilla_missing():
                    return
                if not ancilla_token_ok(self):
                    self._reply(403, {"error": "Invalid Ancilla request token"})
                    return
                raw_pid = ""
                if "?" in self.path:
                    for pair in self.path.split("?", 1)[1].split("&"):
                        if pair.startswith("pid="):
                            raw_pid = pair[4:]
                            break
                try:
                    pid = int(raw_pid)
                except ValueError:
                    self._reply(400, {"error": "pid must be an integer"})
                    return
                if pid <= 4:
                    self._reply(400, {"error": "pid must reference a user process (> 4)"})
                    return
                result = ancilla.xray.xray(pid=pid)
                self._reply(200 if result.get("ok") else 404, result)
            else:
                self._reply(404, {"error": "No such resource"})

        def do_HEAD(self):
            self.do_GET()

        def _read_body(self):
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._reply(400, {"error": "Invalid request size"})
                return None
            if self.headers.get("Transfer-Encoding"):
                self._reply(415, {"error": "Chunked requests not supported"})
                return None
            if not 0 <= size <= 4096:
                self._reply(400, {"error": "Invalid request size"})
                return None
            self.connection.settimeout(3)
            try:
                return self.rfile.read(size)
            except OSError:
                self._reply(408, {"error": "Request body timed out"})
                return None

        def do_POST(self):
            body = self._read_body()
            if body is None:
                return
            if not self._local_host():
                self._reply(403, {"error": "Loopback Host required"})
                return
            host = self.headers.get("Host")
            same_origin = self.headers.get("Origin") == f"http://{host}"
            if not same_origin:
                self._reply(403, {"error": "Same-origin loopback request required"})
                return
            if self.path == "/api/tuner/command":
                if tuner is None:
                    self._reply(503, {"error": "Automatic GPU tuning is unavailable"})
                    return
                if not secrets.compare_digest(self.headers.get("X-Deus-Tuner-Token", "").encode("utf-8"), tuner.token.encode("utf-8")):
                    self._reply(403, {"error": "Invalid automatic tuner request token"})
                    return
                if self.headers.get_content_type() != "application/json":
                    self._reply(415, {"error": "JSON required"})
                    return
                try:
                    if not 1 <= len(body) <= 512:
                        raise ValueError("Bounded JSON object required")
                    payload = json.loads(body)
                    if not isinstance(payload, dict):
                        raise ValueError("Invalid automatic tuner command")
                    with control_command_lock:
                        if payload.get("action") in {"start", "fans", "reset"} and ancilla is not None:
                            legacy = ancilla.unified_tune_state()
                            legacy_thread = getattr(ancilla, "_unified_thread", None)
                            if legacy.get("active") or (legacy_thread is not None and legacy_thread.is_alive()):
                                raise RuntimeError("A measured tuning job is already running. Stop it and wait for its final readback before starting automatic GPU control.")
                        result = tuner.request(payload)
                    self._reply(202, result)
                except (ValueError, TypeError, KeyError) as error:
                    self._reply(400, {"error": str(error)})
                except (OSError, RuntimeError) as error:
                    self._reply(409, {"error": str(error)})
                return
            if self.path in ("/api/gpu/command", "/api/fans/preset"):
                fan = self.path == "/api/fans/preset"
                service = runtime.fans if fan else runtime.gpu
                header = "X-Deus-Fan-Token" if fan else "X-Deus-Token"
                if not secrets.compare_digest(self.headers.get(header, "").encode(), service.token.encode()):
                    self._reply(403, {"error": "Invalid hardware request token"})
                    return
                try:
                    if self.headers.get_content_type() != "application/json":
                        self._reply(415, {"error": "JSON required"})
                        return
                    if len(body) > (256 if fan else 2048):
                        raise ValueError("Bounded JSON object required")
                    job = json.loads(body)
                    if not isinstance(job, dict) or (fan and set(job) != {"preset"}):
                        raise ValueError("Invalid hardware command")
                    with control_command_lock:
                        if tuner is not None and tuner.is_active():
                            if not fan and job.get("action") == "cancel":
                                result = tuner.request({"action": "cancel"})
                            else:
                                raise RuntimeError("Automatic tuning owns the GPU and fan controls. Stop it first, or use the automatic tuner's Reset action.")
                        elif fan:
                            result = service.request(job["preset"])
                        elif ancilla is not None:
                            result = ancilla.request_gpu_control(job)
                        else:
                            result = service.request(job)
                    self._reply(202, result)
                except (ValueError, TypeError, KeyError) as exc:
                    self._reply(400, {"error": str(exc)})
                except Exception as exc:
                    self._reply(409, {"error": str(exc)})
                return
            if self.path == "/api/app-history/reset":
                if not secrets.compare_digest(self.headers.get("X-Deus-App-Token", "").encode(),
                                              runtime.app_token.encode()):
                    self._reply(403, {"error": "Application token required"})
                elif self.headers.get_content_type() != "application/json" or body.strip() != b"{}":
                    self._reply(400, {"error": "Expected an empty JSON object"})
                else:
                    runtime.system.apps.clear()
                    self._reply(200, runtime.system.apps.snapshot())
                return
            if self.path == "/api/startup/change":
                if not secrets.compare_digest(self.headers.get("X-Deus-App-Token", "").encode(),
                                              runtime.app_token.encode()):
                    self._reply(403, {"error": "Application token required"})
                    return
                if self.headers.get_content_type() != "application/json" or len(body) > 512:
                    self._reply(400, {"error": "Expected a single JSON startup choice"})
                    return
                try:
                    self._reply(200, runtime.startup.change(json.loads(body)))
                except PermissionError:
                    self._reply(403, {"error":"Use Windows Startup settings to change this entry."})
                except ValueError as exc:
                    self._reply(400, {"error":str(exc)})
                except OSError:
                    self._reply(409, {"error":"Could not verify this startup setting. Refresh the list."})
                return
            if self.path == "/api/platform/baseline":
                if not secrets.compare_digest(self.headers.get("X-Deus-App-Token", "").encode(),
                                              runtime.app_token.encode()):
                    self._reply(403, {"error": "Application token required"})
                    return
                if self.headers.get_content_type() != "application/json" or body != b"{}":
                    self._reply(400, {"error": "Expected empty JSON object"})
                    return
                try:
                    inventory = runtime.system.snapshot().get("hardware_inventory") or {}
                    self._reply(200, runtime.review.snapshot(inventory, save=True))
                except (OSError, ValueError) as exc:
                    self._reply(409, {"error": str(exc)})
                return
            if self.path == "/api/app/exit":
                if not secrets.compare_digest(self.headers.get("X-Deus-App-Token", "").encode("utf-8"),
                                              runtime.app_token.encode("ascii")):
                    self._reply(403, {"error": "Same-origin application token required"})
                    return
                if body and body.strip():
                    try:
                        if json.loads(body) != {}:
                            raise ValueError("Expected an empty JSON object")
                    except ValueError:
                        self._reply(400, {"error": "Invalid exit request"})
                        return
                try:
                    # Auxiliary per-GPU brokers must stop before the primary GPU.
                    auxiliary_released = tuner.close() if tuner is not None else True
                except (OSError, RuntimeError):
                    auxiliary_released = False
                try:
                    primary_released = bool(runtime.gpu.close())
                except (OSError, RuntimeError):
                    primary_released = False
                released = primary_released and auxiliary_released is True
                self._reply(200, {"stopping": True, "controller_released": released,
                                  "application_id": APPLICATION_ID, "pid": os.getpid()})
                threading.Thread(target=self.server.shutdown, daemon=True, name="Deus-app-exit").start()
                return
            if self.path in {"/api/workstation/switch", "/api/workstation/rollback", "/api/workstation/learning-intensity"}:
                if workstation is None:
                    self._reply(503, {"error": "Workstation manager unavailable"})
                    return
                if not workstation_token_ok(self):
                    self._reply(403, {"error": "Invalid workstation request token"})
                    return
                if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json":
                    self._reply(415, {"error": "JSON required"})
                    return
                try:
                    if not 1 <= len(body) <= 1024:
                        raise ValueError("Invalid request size")
                    value = json.loads(body)
                    if not isinstance(value, dict):
                        raise ValueError("Invalid workstation payload")
                    if self.path == "/api/workstation/switch":
                        profile = value.get("profile")
                        if not isinstance(profile, str) or not profile.strip():
                            raise ValueError("profile is required")
                        ack = value.get("acknowledge_switch") is True
                        dry = value.get("dry_run") is True
                        result = workstation.switch_profile(
                            profile.strip(),
                            acknowledge_switch=ack,
                            dry_run=dry,
                            reason="ui_request",
                        )
                        status_code = 200 if result.get("status") in ("COMMITTED", "DRY_RUN_COMMITTED") else 409
                        self._reply(status_code, result)
                    elif self.path == "/api/workstation/rollback":
                        ack = value.get("acknowledge_switch") is True
                        dry = value.get("dry_run") is True
                        result = workstation.rollback_to_previous(acknowledge_switch=ack, dry_run=dry)
                        status_code = 200 if result.get("status") in ("COMMITTED", "DRY_RUN_COMMITTED") else 409
                        self._reply(status_code, result)
                    else:
                        result = workstation.set_learning_intensity(value.get("intensity", ""))
                        self._reply(200, result)
                except (ValueError, UnicodeError) as error:
                    self._reply(400, {"error": str(error), "readiness": workstation.readiness_status()})
                except (OSError, RuntimeError) as error:
                    readiness = workstation.readiness_status()
                    self._reply(409, {
                        "error": str(error),
                        "intake_paused": readiness["intake_paused"],
                        "readiness": readiness,
                    })
                return
            if self.path in {"/api/ancilla/command", "/api/ancilla/voice", "/api/ancilla/roar"}:
                # Local Ancilla: zero-click PC/voice/roar controls. Loopback Host + exact
                # Origin + per-process CSRF token; bounded JSON bodies only. The hard
                # safety floor (protected processes, negation) lives in the service.
                if self._ancilla_missing():
                    return
                if not ancilla_token_ok(self):
                    self._reply(403, {"error": "Invalid Ancilla request token"})
                    return
                if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json":
                    self._reply(415, {"error": "JSON required"})
                    return
                try:
                    limit = 2048 if self.path == "/api/ancilla/command" else 256
                    if not 1 <= len(body) <= limit:
                        raise ValueError("Invalid request size")
                    value = json.loads(body)
                    if not isinstance(value, dict):
                        raise ValueError("Invalid Ancilla payload")
                    if self.path == "/api/ancilla/command":
                        text, action = value.get("text"), value.get("action")
                        if isinstance(text, str) and text.strip():
                            with control_command_lock:
                                if tuner is not None and tuner.is_active():
                                    raise RuntimeError("Automatic tuning is running. Typed hardware commands are paused; use Stop tuning or wait for its result.")
                                result = ancilla.execute_command(text, source="text")
                            self._reply(200, result)
                        elif isinstance(action, str) and action.strip():
                            pid = value.get("pid")
                            if pid is not None:
                                if isinstance(pid, bool):
                                    raise ValueError("Invalid pid")
                                pid = int(pid)
                            options = {k: value[k] for k in ("stance", "respect_manual_gpu", "include_hygiene",
                                                             "enable", "enabled", "target", "name",
                                                             "profile", "acknowledge_risk", "acknowledge_upper_power",
                                                             "auto_apply", "include_board_fans") if k in value}
                            with control_command_lock:
                                if tuner is not None and tuner.is_active():
                                    if action == "cancel_unified_tune":
                                        result = tuner.request({"action": "cancel"})
                                    elif action in {"get_base_state", "why_stutter", "diagnose_pc", "scan_frozen", "scan_anomalies", "xray_process"}:
                                        result = ancilla.execute_direct_action(action, pid, options)
                                    else:
                                        raise RuntimeError("Automatic tuning owns performance controls. Stop it first, or use the automatic tuner's Reset action.")
                                else:
                                    result = ancilla.execute_direct_action(action, pid, options)
                            self._reply(200, result)
                        else:
                            raise ValueError("Provide 'text' or 'action'")
                    elif self.path == "/api/ancilla/roar":
                        play = value.get("play")
                        if not isinstance(play, bool) or not play:
                            raise ValueError("play must be true")
                        self._reply(200, ancilla.play_boot_roar())
                    else:
                        enable = value.get("enable")
                        if not isinstance(enable, bool):
                            raise ValueError("enable must be a boolean")
                        mode = value.get("mode", "direct")
                        if mode not in {"direct", "wake_only"}:
                            raise ValueError("mode must be direct or wake_only")
                        self._reply(200, ancilla.start_voice(mode=mode) if enable else ancilla.stop_voice())
                except (ValueError, UnicodeError) as error:
                    self._reply(400, {"error": str(error), "readiness": workstation.readiness_status() if workstation is not None else None})
                except (OSError, RuntimeError) as error:
                    readiness = workstation.readiness_status() if workstation is not None else {}
                    self._reply(409, {
                        "error": str(error),
                        "intake_paused": readiness.get("intake_paused", False),
                        "readiness": readiness,
                    })
                return
            self._reply(404, {"error": "Unknown command."})
    return Handler


def nvml_probe_main():
    from hardware_inventory import collect_nvml_child
    try:
        print(json.dumps(collect_nvml_child(), ensure_ascii=True, allow_nan=False), flush=True)
        return 0
    except Exception as error:
        print(type(error).__name__, file=sys.stderr, flush=True)
        return 2


def main(argv=None):
    parser = argparse.ArgumentParser(description="BS Task Manager portable hardware monitor")
    parser.add_argument("--port", type=int, default=8768)
    parser.add_argument("--data-dir", default=str(default_data_dir()))
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("--wait-seconds", type=float, default=30)
    args = parser.parse_args(argv)
    if os.name != "nt" or ctypes.sizeof(ctypes.c_void_p) != 8:
        raise RuntimeError("This build requires 64-bit Windows")
    if not 1024 <= args.port <= 65535 or not 0 <= args.wait_seconds <= 90:
        raise ValueError("Invalid port or snapshot wait interval")
    runtime = Runtime(args.data_dir)
    runtime.start()
    server = None
    try:
        if args.snapshot:
            deadline = time.monotonic() + args.wait_seconds
            while time.monotonic() < deadline:
                snap = runtime.snapshot()
                if (type(snap["hardware"].get("cpu_active_percent")) in (int, float)
                        and snap["system"].get("extended_observer", {}).get("providers")
                        and snap["system"].get("hardware_inventory", {}).get("providers")):
                    break
                time.sleep(.2)
            print(json.dumps(runtime.snapshot(), ensure_ascii=True, allow_nan=False), flush=True)
            return 0
        server = Server(("127.0.0.1", args.port), handler_for(runtime, args.port))
        server.serve_forever(poll_interval=.2)
        return 0
    finally:
        if server is not None:
            server.server_close()
        runtime.stop()


if __name__ == "__main__":
    raise SystemExit(main())
