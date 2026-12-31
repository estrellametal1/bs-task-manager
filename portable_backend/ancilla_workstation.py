"""Ancilla v0.14.2 AI Workstation Resource Manager & 12-Step Transactional Switcher.

Config-driven (workstation_profiles.json), loopback-only, hardware-UUID-bound,
strictly read-only on external SQLite state (?mode=ro), fail-closed hardware health
gated, Verdant Vision (:8772) + Verdant Mind v1.5 telemetry integrated, and
privacy-scrubbed. Never touches unrelated user applications, credentials, or
paused dispatch flags.
"""
from __future__ import annotations

import collections
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import copy
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request
import uuid as uuid_mod

import psutil

SCHEMA_PROFILES = "deus-workstation-profiles/v1"
SCHEMA_JOURNAL = "deus-workstation-journal/v1"
SCHEMA_SNAPSHOT = "deus-workstation-status/v1"
SCHEMA_INTAKE_SENTINEL = "ancilla-intake-pause-sentinel/v1"

READINESS_STARTING = "STARTING"
READINESS_READY = "READY"
READINESS_DEGRADED = "DEGRADED"
READINESS_FAILED = "FAILED"
READINESS_STATES = (
    READINESS_STARTING,
    READINESS_READY,
    READINESS_DEGRADED,
    READINESS_FAILED,
)

REPLAY_MODE_VERIFIED = "verified_context_replay"
REPLAY_MODE_RECEIPT = "metadata_checkpoint_receipt"

DEFAULT_VISION_ORIGIN = "http://127.0.0.1:8772"
VISION_PROBE_TIMEOUT_S = 0.8

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
VALID_LEARNING_INTENSITIES = frozenset({"research", "creative", "gaming", "idle"})
DEFAULT_READY_TIMEOUT_S = 90.0
DEFAULT_READY_POLL_INTERVAL_S = 0.5
MANAGED_ENGINE_BINARIES = frozenset({
    "basalt.exe", "basalt",
    "llama-server.exe", "llama-server",
    "strata.exe", "strata",
})


def default_global_intake_sentinel_path() -> Path:
    """Resolve the shared cross-process intake-pause sentinel file path (VM-R2).

    Defaults to %LOCALAPPDATA%\\BSTaskManager\\ancilla_intake_paused.json so
    cooperating Hermes/Ancilla clients observe profile-switch pause globally.
    """
    override = os.environ.get("DEUS_ANCILLA_INTAKE_SENTINEL")
    if override and override.strip():
        return Path(override).expanduser().resolve()
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app and local_app.strip():
        return Path(local_app) / "BSTaskManager" / "ancilla_intake_paused.json"
    return Path(tempfile.gettempdir()) / "BSTaskManager" / "ancilla_intake_paused.json"


def read_global_intake_sentinel(path: Path | str | None = None) -> dict[str, Any]:
    """Read the shared intake-pause sentinel safely without raising."""
    target = Path(path).expanduser().resolve() if path else default_global_intake_sentinel_path()
    if not target.is_file():
        return {"exists": False, "paused": False, "path": str(target), "tx_id": None}
    try:
        raw = target.read_bytes()[:16384]
        doc = json.loads(raw.decode("utf-8-sig"))
        if isinstance(doc, dict):
            return {
                "exists": True,
                "paused": bool(doc.get("paused", True)),
                "path": str(target),
                "tx_id": _clean_text(doc.get("tx_id"), 80),
                "from_profile": _clean_text(doc.get("from_profile"), 64),
                "to_profile": _clean_text(doc.get("to_profile"), 64),
                "since_utc": _clean_text(doc.get("since_utc") or doc.get("since"), 64),
                "step": _int_num(doc.get("step")),
            }
    except (OSError, ValueError):
        # Fail closed on unreadable/corrupt sentinel file
        return {"exists": True, "paused": True, "path": str(target), "tx_id": None, "error": "unreadable_sentinel"}
    return {"exists": True, "paused": True, "path": str(target), "tx_id": None}


class IntakePausedError(RuntimeError):
    """Raised when a switch request arrives while workstation intake is paused."""

STEP_NAMES = (
    (1, "stop_intake", "Stop accepting new assignments on affected engines"),
    (2, "drain_inference", "Drain active inference requests"),
    (3, "save_agent_objectives", "Save unfinished agent objectives"),
    (4, "checkpoint_state", "Checkpoint conversation, project state & KV reconstruction metadata"),
    (5, "unload_models", "Unload affected models cleanly (managed PIDs only)"),
    (6, "confirm_vram_release", "Confirm VRAM release per hardware UUID"),
    (7, "assign_gpu_uuids", "Assign GPU resources deterministically by hardware UUID"),
    (8, "load_target_config", "Load target profile engine configuration"),
    (9, "health_and_smoke_check", "Run health & live inference smoke check"),
    (10, "restore_agents", "Restore eligible agents"),
    (11, "resume_scheduling", "Resume scheduling & Verdant Mind learning intensity"),
    (12, "rollback_or_finalize", "Finalize commit or execute automatic rollback"),
)


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _num(val: Any) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
        return float(val)
    return None


def _int_num(val: Any) -> int | None:
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if isinstance(val, float) and math.isfinite(val) and int(val) == val:
        return int(val)
    return None


def _clean_text(val: Any, limit: int = 160) -> str | None:
    if not isinstance(val, str):
        return None
    cleaned = "".join(ch for ch in val if ch.isprintable()).strip()[:limit]
    return cleaned or None


def _atomic_write_json(path: Path, payload: Any) -> str:
    """Write JSON atomically via same-directory tempfile + os.replace; return SHA-256."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, indent=2, sort_keys=True, allow_nan=False, ensure_ascii=True) + "\n").encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return digest


def _validate_loopback_origin(raw_url: str) -> str:
    parsed = urllib.parse.urlsplit(raw_url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("URL userinfo is forbidden")
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise ValueError(f"Refusing non-loopback endpoint host: {host!r}")
    address = f"[{host}]" if ":" in host else host
    return f"{parsed.scheme}://{address}{':' + str(parsed.port) if parsed.port is not None else ''}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)

    def http_error_301(self, req, fp, code, msg, headers):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)

    http_error_302 = http_error_301
    http_error_303 = http_error_301
    http_error_307 = http_error_301
    http_error_308 = http_error_301


_LOOPBACK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _loopback_port_open(origin: str, timeout: float = 0.2) -> bool:
    """Fast non-blocking TCP reachability probe so closed Windows loopback ports fail in <=200ms."""
    safe_origin = _validate_loopback_origin(origin)
    parsed = urllib.parse.urlsplit(safe_origin)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _loopback_get_json(origin: str, path: str, timeout: float = 1.2, max_bytes: int = 1048576) -> tuple[int, Any, float]:
    """Read JSON from a strictly loopback origin. Returns (http_code, data_or_none, elapsed_ms)."""
    safe_origin = _validate_loopback_origin(origin)
    url = safe_origin + path
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    t0 = time.monotonic()
    try:
        with _LOOPBACK_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes + 1)
            elapsed = round((time.monotonic() - t0) * 1000.0, 2)
            if len(raw) > max_bytes:
                return resp.status, None, elapsed
            return resp.status, json.loads(raw.decode("utf-8", "replace")), elapsed
    except urllib.error.HTTPError as exc:
        elapsed = round((time.monotonic() - t0) * 1000.0, 2)
        try:
            body = json.loads(exc.read(65536).decode("utf-8", "replace"))
        except Exception:
            body = None
        return exc.code, body, elapsed
    except Exception:
        return 0, None, round((time.monotonic() - t0) * 1000.0, 2)


def _loopback_post_json(origin: str, path: str, payload: dict[str, Any], timeout: float = 4.0) -> tuple[int, Any, float]:
    """POST bounded JSON to a strictly loopback origin (smoke check / graceful unload)."""
    safe_origin = _validate_loopback_origin(origin)
    url = safe_origin + path
    body = json.dumps(payload, allow_nan=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.monotonic()
    try:
        with _LOOPBACK_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read(262144)
            elapsed = round((time.monotonic() - t0) * 1000.0, 2)
            try:
                return resp.status, json.loads(raw.decode("utf-8", "replace")), elapsed
            except Exception:
                return resp.status, None, elapsed
    except urllib.error.HTTPError as exc:
        elapsed = round((time.monotonic() - t0) * 1000.0, 2)
        return exc.code, None, elapsed
    except Exception:
        return 0, None, round((time.monotonic() - t0) * 1000.0, 2)


def _parse_kv_room_bytes(raw: Any) -> int | None:
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    if isinstance(raw, str):
        parts = raw.split(":")
        if len(parts) >= 2 and parts[1].isdigit():
            return int(parts[1])
    return None


def default_profiles_config(data_dir: Path | None = None) -> dict[str, Any]:
    """Portable, privacy-clean workstation profile catalog (overridden by workstation_profiles.json)."""
    base = Path(data_dir).resolve() if data_dir else (Path.cwd() / "data")
    hermes_home = os.environ.get("HERMES_HOME")
    kanban_db = str(Path(hermes_home) / "kanban.db") if hermes_home else ""
    a2a_dir = str(Path(hermes_home) / "a2a_conversations") if hermes_home else ""
    return {
        "schema": SCHEMA_PROFILES,
        "default_profile": "creative_studio",
        "ready_timeout_s": DEFAULT_READY_TIMEOUT_S,
        "ready_poll_interval_s": DEFAULT_READY_POLL_INTERVAL_S,
        "checkpoint_dir": str(base / "checkpoints" / "workstation"),
        "kanban_db_path": kanban_db,
        "a2a_dir": a2a_dir,
        "verdant_metrics_path": str(base / "verdant_metrics.json"),
        "vision_origin": DEFAULT_VISION_ORIGIN,
        "global_intake_sentinel_path": "",
        "hooks_dir": str(base / "hooks"),
        "gpus": {
            "primary": {"role": "primary", "label": "Primary GPU", "uuid": ""},
            "secondary": {"role": "secondary", "label": "Secondary GPU", "uuid": ""},
        },
        "endpoints": [
            {
                "id": "basalt_primary",
                "label": "Basalt Primary (:18434)",
                "kind": "basalt",
                "origin": "http://127.0.0.1:18434",
                "gpu_role": "primary",
                "gpu_uuid": "",
            },
            {
                "id": "basalt_secondary",
                "label": "Basalt Secondary (:18435)",
                "kind": "basalt",
                "origin": "http://127.0.0.1:18435",
                "gpu_role": "secondary",
                "gpu_uuid": "",
            },
            {
                "id": "ollama_local",
                "label": "Ollama (:11434)",
                "kind": "ollama",
                "origin": "http://127.0.0.1:11434",
                "gpu_role": "secondary",
                "gpu_uuid": "",
            },
        ],
        "profiles": {
            "max_ai_swarm": {
                "id": "max_ai_swarm",
                "name": "MAX AI SWARM",
                "short_label": "Swarm",
                "description": "High-concurrency multi-agent inference across both GPUs (primary reasoning lanes + secondary verifier/draft lanes).",
                "learning_intensity": "research",
                "default": False,
                "gpu_assignments": {
                    "primary": {"workload": "primary_swarm_inference", "exclusive": True},
                    "secondary": {"workload": "verifier_and_specialist_inference", "exclusive": True},
                },
                "engines": [
                    {
                        "endpoint_id": "basalt_primary",
                        "gpu_role": "primary",
                        "gpu_uuid": "",
                        "required": False,
                        "drain_timeout_s": 15.0,
                        "vram_release_target_mib": 1024,
                        "vram_release_timeout_s": 10.0,
                        "ready_timeout_s": DEFAULT_READY_TIMEOUT_S,
                        "health_path": "/health",
                        "smoke_check": False,
                    },
                    {
                        "endpoint_id": "basalt_secondary",
                        "gpu_role": "secondary",
                        "gpu_uuid": "",
                        "required": False,
                        "drain_timeout_s": 15.0,
                        "vram_release_target_mib": 1024,
                        "vram_release_timeout_s": 10.0,
                        "ready_timeout_s": DEFAULT_READY_TIMEOUT_S,
                        "health_path": "/health",
                        "smoke_check": False,
                    },
                ],
            },
            "max_intelligence": {
                "id": "max_intelligence",
                "name": "MAX INTELLIGENCE",
                "short_label": "Max Intel",
                "description": "Maximum single-model reasoning capacity spanning primary + peer GPU VRAM and host RAM.",
                "learning_intensity": "research",
                "default": False,
                "gpu_assignments": {
                    "primary": {"workload": "frontier_reasoning_primary", "exclusive": True},
                    "secondary": {"workload": "frontier_reasoning_peer", "exclusive": True},
                },
                "engines": [
                    {
                        "endpoint_id": "basalt_primary",
                        "gpu_role": "primary",
                        "gpu_uuid": "",
                        "required": False,
                        "drain_timeout_s": 20.0,
                        "vram_release_target_mib": 1024,
                        "vram_release_timeout_s": 10.0,
                        "ready_timeout_s": DEFAULT_READY_TIMEOUT_S,
                        "health_path": "/health",
                        "smoke_check": False,
                    },
                ],
            },
            "creative_studio": {
                "id": "creative_studio",
                "name": "CREATIVE STUDIO",
                "short_label": "Creative",
                "description": "Default desktop profile: primary GPU dedicated to video/3D/audio creation while secondary GPU sustains local assistant inference.",
                "learning_intensity": "creative",
                "default": True,
                "gpu_assignments": {
                    "primary": {"workload": "creative_render_and_video", "exclusive": False},
                    "secondary": {"workload": "assistant_inference", "exclusive": True},
                },
                "engines": [
                    {
                        "endpoint_id": "basalt_secondary",
                        "gpu_role": "secondary",
                        "gpu_uuid": "",
                        "required": False,
                        "drain_timeout_s": 12.0,
                        "vram_release_target_mib": 1024,
                        "vram_release_timeout_s": 10.0,
                        "ready_timeout_s": DEFAULT_READY_TIMEOUT_S,
                        "health_path": "/health",
                        "smoke_check": False,
                    },
                ],
            },
            "game_development": {
                "id": "game_development",
                "name": "GAME DEVELOPMENT",
                "short_label": "Game Dev",
                "description": "Primary GPU reserved for game engine & low-latency frames; secondary GPU runs compact 100% VRAM-resident assistant with zero host-RAM spill.",
                "learning_intensity": "gaming",
                "default": False,
                "gpu_assignments": {
                    "primary": {"workload": "game_engine_and_playtest", "exclusive": False},
                    "secondary": {"workload": "low_overhead_assistant", "exclusive": True},
                },
                "engines": [
                    {
                        "endpoint_id": "ollama_local",
                        "gpu_role": "secondary",
                        "gpu_uuid": "",
                        "required": False,
                        "drain_timeout_s": 10.0,
                        "vram_release_target_mib": 1024,
                        "vram_release_timeout_s": 10.0,
                        "ready_timeout_s": DEFAULT_READY_TIMEOUT_S,
                        "health_path": "/api/tags",
                        "smoke_check": False,
                    },
                ],
            },
        },
    }


def resolve_config_path(data_dir: Path | None = None, explicit_path: Path | str | None = None) -> Path | None:
    if explicit_path:
        p = Path(explicit_path).expanduser().resolve()
        return p if p.is_file() else p
    env_cfg = os.environ.get("DEUS_WORKSTATION_CONFIG")
    if env_cfg:
        p = Path(env_cfg).expanduser().resolve()
        if p.is_file():
            return p
    if data_dir is not None:
        cand = Path(data_dir).resolve() / "workstation_profiles.json"
        if cand.is_file():
            return cand
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        cand = Path(local_app) / "DeusTaskManager" / "workstation_profiles.json"
        if cand.is_file():
            return cand
    return None


def load_workstation_config(data_dir: Path | None = None, explicit_path: Path | str | None = None) -> tuple[dict[str, Any], str]:
    """Load config-driven workstation_profiles.json with safe portable fallback."""
    cfg = default_profiles_config(data_dir)
    path = resolve_config_path(data_dir, explicit_path)
    source = "builtin_defaults"
    if path is not None and path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                for key in ("schema", "default_profile", "checkpoint_dir", "kanban_db_path",
                            "a2a_dir", "verdant_metrics_path", "vision_origin",
                            "global_intake_sentinel_path", "hooks_dir"):
                    if isinstance(raw.get(key), str) and raw[key].strip():
                        cfg[key] = raw[key].strip()
                for nkey in ("ready_timeout_s", "ready_poll_interval_s"):
                    nval = _num(raw.get(nkey))
                    if nval is not None and nval > 0:
                        cfg[nkey] = nval
                if isinstance(raw.get("gpus"), dict):
                    cfg["gpus"] = raw["gpus"]
                if isinstance(raw.get("endpoints"), list) and raw["endpoints"]:
                    cfg["endpoints"] = raw["endpoints"]
                if isinstance(raw.get("profiles"), dict) and raw["profiles"]:
                    merged = copy.deepcopy(cfg["profiles"])
                    for pid, pspec in raw["profiles"].items():
                        if isinstance(pspec, dict):
                            base_p = copy.deepcopy(merged.get(pid, {}))
                            base_p.update(pspec)
                            base_p["id"] = pid
                            merged[pid] = base_p
                    cfg["profiles"] = merged
                source = str(path)
        except (OSError, ValueError):
            source = "builtin_defaults (config_unreadable)"
    # Environment overrides for paths (optional)
    for env_key, cfg_key in (
        ("DEUS_WORKSTATION_CHECKPOINT_DIR", "checkpoint_dir"),
        ("DEUS_KANBAN_DB", "kanban_db_path"),
        ("DEUS_VERDANT_METRICS", "verdant_metrics_path"),
        ("DEUS_VERDANT_VISION_ORIGIN", "vision_origin"),
        ("DEUS_ANCILLA_INTAKE_SENTINEL", "global_intake_sentinel_path"),
        ("DEUS_WORKSTATION_HOOKS_DIR", "hooks_dir"),
    ):
        val = os.environ.get(env_key)
        if val and val.strip():
            cfg[cfg_key] = val.strip()
    return cfg, source


# ---------------------------------------------------------------------------
# Multi-Endpoint Inference Telemetry Collector (Basalt / llama.cpp / Ollama)
# ---------------------------------------------------------------------------

def _probe_basalt_endpoint(ep: dict[str, Any], timeout: float = 1.0) -> dict[str, Any]:
    origin = ep["origin"]
    now_ms = int(time.time() * 1000)
    base = {
        "id": ep["id"],
        "label": ep.get("label") or ep["id"],
        "kind": ep.get("kind") or "basalt",
        "origin": origin,
        "gpu_role": ep.get("gpu_role"),
        "gpu_uuid": ep.get("gpu_uuid") or None,
        "reachable": False,
        "loaded": False,
        "loading": False,
        "http_status": 0,
        "readiness_state": "OFFLINE",
        "model": None,
        "quantization": None,
        "prefill_tok_s": None,
        "decode_tok_s": None,
        "aggregate_throughput_tok_s": None,
        "ttft_s": None,
        "active_lanes": 0,
        "slots_total": 0,
        "slots_queued": 0,
        "decoding_slots": 0,
        "prefilling_slots": 0,
        "requests_total": None,
        "configured_ctx": None,
        "populated_ctx": 0,
        "elastic_kv_ceiling": None,
        "draft_accept_pct": None,
        "preemptions": None,
        "preemptions_status": "unavailable",
        "expert_distribution": {"status": "unavailable"},
        "kv_allocation": {"status": "unavailable"},
        "slots": [],
        "probe_latency_ms": None,
        "sampled_at_ms": now_ms,
        "error": None,
    }
    try:
        _validate_loopback_origin(origin)
    except ValueError as exc:
        base["error"] = str(exc)
        return base

    if not _loopback_port_open(origin, timeout=min(0.25, timeout)):
        base["error"] = "endpoint offline"
        return base

    st_code, status_doc, st_ms = _loopback_get_json(origin, "/v1/status", timeout=timeout)
    sl_code, slots_raw, _ = _loopback_get_json(origin, "/slots", timeout=timeout)
    mt_code, metrics_doc, _ = _loopback_get_json(origin, "/metrics", timeout=timeout)
    health_doc = models_doc = props_doc = None
    h_code = 0
    m_code = 0
    if not (isinstance(status_doc, dict) and status_doc) or st_code in (0, 404, 503):
        h_code, health_doc, h_ms = _loopback_get_json(origin, "/health", timeout=timeout)
        if st_code == 0:
            st_ms = h_ms
        if h_code or sl_code or mt_code or st_code:
            m_code, models_doc, _ = _loopback_get_json(origin, "/v1/models", timeout=timeout)
            _, props_doc, _ = _loopback_get_json(origin, "/props", timeout=timeout)

    codes = (st_code, sl_code, mt_code, h_code, m_code)
    saw_503 = any(code == 503 for code in codes)
    saw_5xx = any(code >= 500 for code in codes if code)
    primary_code = next((c for c in (h_code, st_code, m_code, sl_code, mt_code) if c), 0)
    reachable = (
        any((code and (200 <= code < 500 or code == 503)) for code in codes)
        or saw_5xx
        or isinstance(status_doc, dict)
        or isinstance(slots_raw, list)
        or isinstance(health_doc, dict)
        or isinstance(models_doc, dict)
    )
    base["probe_latency_ms"] = st_ms
    base["http_status"] = 503 if saw_503 else primary_code
    if not reachable:
        base["error"] = "endpoint offline"
        base["readiness_state"] = "OFFLINE"
        return base

    base["reachable"] = True
    status_d = status_doc if isinstance(status_doc, dict) else {}
    health_d = health_doc if isinstance(health_doc, dict) else {}
    metrics_d = metrics_doc if isinstance(metrics_doc, dict) else {}
    props_d = props_doc if isinstance(props_doc, dict) else {}
    engine_meta = metrics_d.get("engine") if isinstance(metrics_d.get("engine"), dict) else {}

    slots_out = []
    if isinstance(slots_raw, list):
        for s in slots_raw[:128]:
            if not isinstance(s, dict):
                continue
            offered = _int_num(s.get("drafts_offered")) or 0
            accepted = _int_num(s.get("drafts_accepted")) or 0
            hit = s.get("hit") if isinstance(s.get("hit"), dict) else {}
            vram_hit = _num(hit.get("vram"))
            cpu_hit = _num(hit.get("cpu"))
            tok_s = _num(s.get("tok_s"))
            prompt_tokens = _int_num(s.get("prompt_tokens")) or 0
            prompt_ms = _num(s.get("prompt_ms"))
            slot_pp = round(prompt_tokens / (prompt_ms / 1000.0), 1) if (prompt_tokens > 0 and prompt_ms and prompt_ms > 0) else None
            slots_out.append({
                "id": _int_num(s.get("id")),
                "state": _clean_text(s.get("state"), 32) or ("processing" if s.get("is_processing") else "idle"),
                "is_processing": bool(s.get("is_processing")),
                "model": _clean_text(s.get("model"), 96),
                "tok_s": round(tok_s, 1) if tok_s is not None else None,
                "prefill_tok_s": slot_pp,
                "generated": _int_num(s.get("generated")) or 0,
                "prompt_tokens": prompt_tokens,
                "prefill_done": _int_num(s.get("prefill_done")) or 0,
                "ctx_used": _int_num(s.get("ctx_used")) or 0,
                "n_ctx": _int_num(s.get("n_ctx")) or 0,
                "ttft_s": round(t, 2) if (t := _num(s.get("ttft_s"))) is not None else None,
                "prompt_ms": round(prompt_ms, 1) if prompt_ms is not None else None,
                "drafts_offered": offered,
                "drafts_accepted": accepted,
                "draft_accept_pct": round(100.0 * accepted / offered, 1) if offered > 0 else None,
                "vram_hit_pct": round(100.0 * vram_hit, 1) if vram_hit is not None else None,
                "cpu_hit_pct": round(100.0 * cpu_hit, 1) if cpu_hit is not None else None,
            })

    active_list = [s for s in slots_out if s["is_processing"]]
    decoding_list = [
        s for s in active_list
        if s["state"].lower() == "decoding" or ((s["tok_s"] or 0.0) > 0 and s["generated"] > 0)
    ]
    prefilling_list = [
        s for s in active_list
        if s["state"].lower() in ("prefill", "prefilling")
        or (s["prompt_tokens"] > 0 and s["prefill_done"] < s["prompt_tokens"])
    ]
    decode_rates = [float(s["tok_s"]) for s in active_list if s["tok_s"] is not None and s["tok_s"] > 0]
    agg_decode = round(sum(decode_rates), 1) if decode_rates else (0.0 if active_list else None)

    last_timings = status_d.get("last_timings") if isinstance(status_d.get("last_timings"), dict) else {}
    metrics_hist = metrics_d.get("history") if isinstance(metrics_d.get("history"), dict) else metrics_d

    prefill_tps = _num(last_timings.get("prompt_per_second"))
    if prefill_tps is None:
        raw_pp = metrics_hist.get("prefill_tok_s_mean") or metrics_hist.get("prefill_tok_s")
        if isinstance(raw_pp, list) and raw_pp:
            prefill_tps = _num(raw_pp[-1])
    if prefill_tps is None:
        slot_pps = [s["prefill_tok_s"] for s in active_list if s["prefill_tok_s"] is not None]
        if slot_pps:
            prefill_tps = round(sum(slot_pps) / len(slot_pps), 1)

    if agg_decode is None:
        agg_decode = _num(last_timings.get("predicted_per_second"))
        if agg_decode is not None:
            agg_decode = round(agg_decode, 1)

    ttfts = [s["ttft_s"] for s in active_list if s["ttft_s"] is not None]
    ttft_s = round(sum(ttfts) / len(ttfts), 2) if ttfts else None

    tot_offered = sum(s["drafts_offered"] for s in active_list)
    tot_accepted = sum(s["drafts_accepted"] for s in active_list)
    if tot_offered > 0:
        draft_pct = round(100.0 * tot_accepted / tot_offered, 1)
    elif (_int_num(last_timings.get("draft_n")) or 0) > 0:
        draft_pct = round(100.0 * float(last_timings.get("draft_n_accepted") or 0) / float(last_timings["draft_n"]), 1)
    else:
        draft_pct = None

    ctx_info = status_d.get("context") if isinstance(status_d.get("context"), dict) else {}
    conc = status_d.get("concurrency") if isinstance(status_d.get("concurrency"), dict) else {}
    activity = status_d.get("activity") if isinstance(status_d.get("activity"), dict) else {}

    preemptions = None
    for container in (activity, conc, status_d, engine_meta, metrics_d):
        if isinstance(container, dict):
            for key in ("preemptions", "kv_preemptions", "evictions", "preempted"):
                val = _int_num(container.get(key))
                if val is not None:
                    preemptions = val
                    break
        if preemptions is not None:
            break

    model_name = (
        _clean_text(status_d.get("model"), 96)
        or _clean_text(health_d.get("model"), 96)
        or _clean_text(engine_meta.get("model"), 96)
    )
    if not model_name and isinstance(models_doc, dict) and isinstance(models_doc.get("data"), list) and models_doc["data"]:
        first_m = models_doc["data"][0]
        if isinstance(first_m, dict):
            model_name = _clean_text(first_m.get("id"), 96)

    loading_flag = bool(
        saw_503
        or status_d.get("loading")
        or health_d.get("loading")
        or str(health_d.get("status") or "").strip().lower() in ("loading", "loading model", "starting")
        or str(status_d.get("status") or "").strip().lower() in ("loading", "loading model", "starting")
    )
    loaded_flag = False if loading_flag else (
        status_d.get("loaded") if isinstance(status_d.get("loaded"), bool) else (
            health_d.get("loaded") if isinstance(health_d.get("loaded"), bool) else (
                health_d.get("status") == "ok" or bool(model_name)
            )
        )
    )
    if loading_flag:
        ep_readiness = READINESS_STARTING
    elif loaded_flag:
        ep_readiness = READINESS_READY
    elif saw_5xx:
        ep_readiness = READINESS_FAILED
    else:
        ep_readiness = READINESS_DEGRADED

    configured_ctx = (
        _int_num(ctx_info.get("native"))
        or _int_num(status_d.get("cache_max_tokens"))
        or _int_num(health_d.get("max_context"))
        or _int_num(engine_meta.get("max_context"))
        or _int_num((props_d.get("default_generation_settings") or {}).get("n_ctx"))
        or (max((s["n_ctx"] for s in slots_out), default=0) or None)
    )
    populated_ctx = sum(s["ctx_used"] for s in active_list)
    elastic_ceiling = _int_num(ctx_info.get("elastic_kv_ceiling")) or _int_num(engine_meta.get("elastic_kv_ceiling"))

    vram_hits = [s["vram_hit_pct"] for s in active_list if s["vram_hit_pct"] is not None]
    cpu_hits = [s["cpu_hit_pct"] for s in active_list if s["cpu_hit_pct"] is not None]
    expert_dist: dict[str, Any]
    if engine_meta or vram_hits or cpu_hits:
        expert_dist = {
            "status": "available",
            "expert_slots": _int_num(engine_meta.get("expert_slots")),
            "expert_cache_mib": _num(engine_meta.get("expert_cache_mib")),
            "arena_mib": _num(engine_meta.get("arena_mib")),
            "vram_free_mib": _num(engine_meta.get("vram_free_mib")),
            "vram_hit_pct": round(sum(vram_hits) / len(vram_hits), 1) if vram_hits else None,
            "cpu_hit_pct": round(sum(cpu_hits) / len(cpu_hits), 1) if cpu_hits else None,
            "gpu_distribution": engine_meta.get("gpu_distribution") if isinstance(engine_meta.get("gpu_distribution"), dict) else None,
        }
    else:
        expert_dist = {"status": "unavailable"}

    kv_type = _clean_text(engine_meta.get("kv"), 32)
    kv_resident = _int_num(engine_meta.get("kv_resident"))
    kv_room_bytes = _parse_kv_room_bytes(engine_meta.get("kv_room"))
    if any(x is not None for x in (kv_type, kv_resident, kv_room_bytes, elastic_ceiling, configured_ctx)):
        kv_alloc = {
            "status": "available",
            "kv_type": kv_type,
            "kv_resident": kv_resident,
            "kv_room_bytes": kv_room_bytes,
            "vram_elastic": bool(engine_meta.get("vram_elastic")) if "vram_elastic" in engine_meta else None,
            "elastic_kv_ceiling": elastic_ceiling,
            "configured_ctx": configured_ctx,
            "populated_ctx": populated_ctx,
        }
    else:
        kv_alloc = {"status": "unavailable"}

    agg_throughput = round(agg_decode, 1) if agg_decode is not None else (round(prefill_tps, 1) if prefill_tps is not None else None)

    base.update({
        "service": _clean_text(status_d.get("service") or health_d.get("service"), 32) or ("basalt" if engine_meta else "llamacpp"),
        "engine": _clean_text(status_d.get("engine") or engine_meta.get("version") or engine_meta.get("engine"), 64),
        "loaded": bool(loaded_flag),
        "loading": loading_flag,
        "readiness_state": ep_readiness,
        "model": model_name,
        "quantization": _clean_text(engine_meta.get("quant") or status_d.get("quant"), 32),
        "prefill_tok_s": round(prefill_tps, 1) if prefill_tps is not None else None,
        "decode_tok_s": agg_decode,
        "aggregate_throughput_tok_s": agg_throughput,
        "ttft_s": ttft_s,
        "active_lanes": len(active_list),
        "slots_total": _int_num(conc.get("serving")) or _int_num(props_d.get("total_slots")) or len(slots_out),
        "slots_queued": _int_num(conc.get("queued")) or 0,
        "decoding_slots": len(decoding_list),
        "prefilling_slots": len(prefilling_list),
        "requests_total": _int_num(activity.get("requests")),
        "configured_ctx": configured_ctx,
        "populated_ctx": populated_ctx,
        "elastic_kv_ceiling": elastic_ceiling,
        "draft_accept_pct": draft_pct,
        "preemptions": preemptions,
        "preemptions_status": "available" if preemptions is not None else "unavailable",
        "expert_distribution": expert_dist,
        "kv_allocation": kv_alloc,
        "slots": slots_out,
    })
    return base


def _probe_ollama_endpoint(ep: dict[str, Any], timeout: float = 1.0) -> dict[str, Any]:
    origin = ep["origin"]
    now_ms = int(time.time() * 1000)
    base = {
        "id": ep["id"],
        "label": ep.get("label") or ep["id"],
        "kind": "ollama",
        "service": "ollama",
        "engine": "ollama",
        "origin": origin,
        "gpu_role": ep.get("gpu_role"),
        "gpu_uuid": ep.get("gpu_uuid") or None,
        "reachable": False,
        "loaded": False,
        "loading": False,
        "http_status": 0,
        "readiness_state": "OFFLINE",
        "model": None,
        "quantization": None,
        "prefill_tok_s": None,
        "decode_tok_s": None,
        "aggregate_throughput_tok_s": None,
        "ttft_s": None,
        "active_lanes": 0,
        "slots_total": 0,
        "slots_queued": 0,
        "decoding_slots": 0,
        "prefilling_slots": 0,
        "requests_total": None,
        "configured_ctx": None,
        "populated_ctx": 0,
        "elastic_kv_ceiling": None,
        "draft_accept_pct": None,
        "preemptions": None,
        "preemptions_status": "unavailable",
        "expert_distribution": {"status": "unavailable"},
        "kv_allocation": {"status": "unavailable"},
        "slots": [],
        "probe_latency_ms": None,
        "sampled_at_ms": now_ms,
        "error": None,
    }
    try:
        _validate_loopback_origin(origin)
    except ValueError as exc:
        base["error"] = str(exc)
        return base

    if not _loopback_port_open(origin, timeout=min(0.25, timeout)):
        base["error"] = "endpoint offline"
        return base

    code, ps_doc, elapsed_ms = _loopback_get_json(origin, "/api/ps", timeout=timeout)
    base["probe_latency_ms"] = elapsed_ms
    base["http_status"] = code
    if code == 503:
        base["reachable"] = True
        base["loading"] = True
        base["readiness_state"] = READINESS_STARTING
        base["error"] = "endpoint loading (HTTP 503)"
        return base
    if code != 200 or not isinstance(ps_doc, dict):
        base["error"] = "endpoint offline" if code == 0 else f"HTTP {code}"
        base["readiness_state"] = READINESS_FAILED if code >= 500 else "OFFLINE"
        return base

    base["reachable"] = True
    models = ps_doc.get("models") if isinstance(ps_doc.get("models"), list) else []
    slots_out = []
    max_ctx = 0
    for idx, m in enumerate(models[:32]):
        if not isinstance(m, dict):
            continue
        ctx = _int_num(m.get("context_length")) or 0
        max_ctx = max(max_ctx, ctx)
        size = _num(m.get("size"))
        size_vram = _num(m.get("size_vram"))
        vram_pct = round(100.0 * size_vram / size, 1) if (size and size > 0 and size_vram is not None) else None
        slots_out.append({
            "id": idx,
            "state": "loaded",
            "is_processing": False,
            "model": _clean_text(m.get("name") or m.get("model"), 96),
            "tok_s": None,
            "prefill_tok_s": None,
            "generated": 0,
            "prompt_tokens": 0,
            "prefill_done": 0,
            "ctx_used": 0,
            "n_ctx": ctx,
            "ttft_s": None,
            "prompt_ms": None,
            "drafts_offered": 0,
            "drafts_accepted": 0,
            "draft_accept_pct": None,
            "vram_hit_pct": vram_pct,
            "cpu_hit_pct": round(100.0 - vram_pct, 1) if vram_pct is not None else None,
            "size_vram_bytes": _int_num(m.get("size_vram")),
        })
    active = models[0] if models and isinstance(models[0], dict) else None
    details = (active or {}).get("details") if isinstance((active or {}).get("details"), dict) else {}
    base.update({
        "loaded": bool(active),
        "readiness_state": READINESS_READY if active else READINESS_DEGRADED,
        "model": _clean_text((active or {}).get("name") or (active or {}).get("model"), 96) if active else None,
        "quantization": _clean_text(details.get("quantization_level"), 32),
        "slots_total": len(slots_out),
        "configured_ctx": max_ctx or None,
        "slots": slots_out,
    })
    return base


def probe_inference_endpoints(endpoints: list[dict[str, Any]], timeout: float = 0.9) -> dict[str, Any]:
    """Probe all configured loopback inference endpoints concurrently and compute totals."""
    valid_eps = [ep for ep in endpoints if isinstance(ep, dict) and ep.get("origin")]

    def _one(ep: dict[str, Any]) -> dict[str, Any]:
        kind = str(ep.get("kind") or "basalt").lower()
        if kind == "ollama":
            return _probe_ollama_endpoint(ep, timeout=timeout)
        return _probe_basalt_endpoint(ep, timeout=timeout)

    if len(valid_eps) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(valid_eps))) as pool:
            rows = list(pool.map(_one, valid_eps))
    else:
        rows = [_one(ep) for ep in valid_eps]
    decode_vals = [r["decode_tok_s"] for r in rows if _num(r.get("decode_tok_s")) is not None]
    prefill_vals = [r["prefill_tok_s"] for r in rows if _num(r.get("prefill_tok_s")) is not None]
    preempt_vals = [r["preemptions"] for r in rows if _int_num(r.get("preemptions")) is not None]
    return {
        "sampled_at": _utc_now(),
        "endpoint_count": len(rows),
        "reachable_count": sum(1 for r in rows if r["reachable"]),
        "loaded_count": sum(1 for r in rows if r["loaded"]),
        "aggregate_decode_tok_s": round(sum(decode_vals), 1) if decode_vals else None,
        "aggregate_prefill_tok_s": round(sum(prefill_vals), 1) if prefill_vals else None,
        "active_lanes_total": sum(int(r.get("active_lanes") or 0) for r in rows),
        "slots_total": sum(int(r.get("slots_total") or 0) for r in rows),
        "slots_queued_total": sum(int(r.get("slots_queued") or 0) for r in rows),
        "preemptions_total": sum(preempt_vals) if preempt_vals else None,
        "endpoints": rows,
    }


# ---------------------------------------------------------------------------
# Agents Deck Collector (STRICTLY Read-Only ?mode=ro Kanban + A2A + OS procs)
# ---------------------------------------------------------------------------

def read_agents_deck(kanban_db_path: str | Path | None, a2a_dir: str | Path | None = None,
                     system_processes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Read-only (?mode=ro) snapshot of Kanban tasks, verification status, A2A state & OS resources."""
    result: dict[str, Any] = {
        "sampled_at": _utc_now(),
        "read_only": True,
        "kanban_available": False,
        "kanban_status": "unavailable",
        "counts": {
            "active": 0,
            "waiting": 0,
            "completed": 0,
            "failed": 0,
            "ready": 0,
            "todo": 0,
            "blocked": 0,
            "archived": 0,
            "total": 0,
        },
        "verification": {
            "verified_done": 0,
            "in_review": 0,
            "failed_runs": 0,
            "timed_out_runs": 0,
            "crashed_runs": 0,
            "blocked_runs": 0,
            "running_runs": 0,
        },
        "active_tasks": [],
        "a2a": {"available": False, "conversation_count": 0, "recent_24h": 0},
        "resources": {"process_count": 0, "cpu_percent": 0.0, "ram_bytes": 0, "groups": []},
    }

    if kanban_db_path:
        db_path = Path(kanban_db_path)
        if db_path.is_file():
            try:
                uri = db_path.resolve().as_uri() + "?mode=ro"
                with closing(sqlite3.connect(uri, uri=True, timeout=0.8)) as conn:
                    conn.execute("PRAGMA query_only=ON")
                    conn.execute("PRAGMA trusted_schema=OFF")
                    deadline = time.monotonic() + 1.5
                    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 2500)

                    status_counts = {}
                    for st, cnt in conn.execute("SELECT status, count(*) FROM tasks GROUP BY status"):
                        status_counts[str(st).lower()] = int(cnt)

                    active_n = status_counts.get("running", 0) + status_counts.get("in_progress", 0)
                    ready_n = status_counts.get("ready", 0)
                    todo_n = status_counts.get("todo", 0)
                    blocked_n = status_counts.get("blocked", 0)
                    waiting_n = ready_n + todo_n + blocked_n + status_counts.get("triage", 0) + status_counts.get("review", 0)
                    completed_n = status_counts.get("done", 0) + status_counts.get("completed", 0)
                    archived_n = status_counts.get("archived", 0)

                    failed_tasks = conn.execute(
                        "SELECT count(*) FROM tasks WHERE consecutive_failures > 0 OR lower(status) IN ('failed','crashed','error')"
                    ).fetchone()[0]

                    run_counts = {}
                    has_runs = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_runs'"
                    ).fetchone()
                    if has_runs:
                        for st, cnt in conn.execute("SELECT status, count(*) FROM task_runs GROUP BY status"):
                            run_counts[str(st).lower()] = int(cnt)

                    active_rows = []
                    for row in conn.execute(
                        """SELECT id, title, status, assignee, priority, worker_pid,
                                  consecutive_failures, completion_contract
                             FROM tasks
                            WHERE lower(status) IN ('running','in_progress','blocked','ready')
                            ORDER BY CASE lower(status)
                                       WHEN 'running' THEN 0
                                       WHEN 'in_progress' THEN 1
                                       WHEN 'blocked' THEN 2
                                       ELSE 3
                                     END, priority DESC
                            LIMIT 15"""
                    ):
                        active_rows.append({
                            "id": _clean_text(row[0], 64),
                            "title": _clean_text(row[1], 120),
                            "status": _clean_text(row[2], 32),
                            "assignee": _clean_text(row[3], 48),
                            "priority": _int_num(row[4]),
                            "worker_pid": _int_num(row[5]),
                            "consecutive_failures": _int_num(row[6]) or 0,
                            "completion_contract": _clean_text(row[7], 48),
                        })

                    result["kanban_available"] = True
                    result["kanban_status"] = "ready"
                    result["counts"] = {
                        "active": active_n,
                        "waiting": waiting_n,
                        "completed": completed_n,
                        "failed": int(failed_tasks),
                        "ready": ready_n,
                        "todo": todo_n,
                        "blocked": blocked_n,
                        "archived": archived_n,
                        "total": sum(status_counts.values()),
                    }
                    result["verification"] = {
                        "verified_done": run_counts.get("done", 0) + run_counts.get("completed", 0),
                        "in_review": run_counts.get("review", 0),
                        "failed_runs": run_counts.get("failed", 0) + run_counts.get("crashed", 0) + run_counts.get("timed_out", 0),
                        "timed_out_runs": run_counts.get("timed_out", 0),
                        "crashed_runs": run_counts.get("crashed", 0),
                        "blocked_runs": run_counts.get("blocked", 0),
                        "running_runs": run_counts.get("running", 0),
                    }
                    result["active_tasks"] = active_rows
            except (OSError, sqlite3.Error, ValueError):
                result["kanban_status"] = "error"

    if a2a_dir:
        a2a_path = Path(a2a_dir)
        if a2a_path.is_dir():
            try:
                cutoff = time.time() - 86400
                total_a2a = 0
                recent_a2a = 0
                for child in a2a_path.iterdir():
                    if child.is_file() and child.name.startswith("ctx-") and child.suffix == ".jsonl":
                        total_a2a += 1
                        try:
                            if child.stat().st_mtime >= cutoff:
                                recent_a2a += 1
                        except OSError:
                            pass
                result["a2a"] = {"available": True, "conversation_count": total_a2a, "recent_24h": recent_a2a}
            except OSError:
                pass

    agent_stems = {
        "hermes", "basalt", "ollama", "ollama app", "llama-server", "strata",
        "codex", "deus_ancilla", "koboldcpp", "lm studio", "claude", "antigravity",
    }
    groups: dict[str, dict[str, Any]] = {}
    total_cpu = 0.0
    total_ram = 0
    total_procs = 0
    for proc in (system_processes or []):
        name = str(proc.get("name") or "").lower().removesuffix(".exe")
        if name not in agent_stems:
            continue
        cpu = _num(proc.get("cpu_percent")) or 0.0
        ram = _int_num(proc.get("ram_bytes")) or 0
        total_cpu += cpu
        total_ram += ram
        total_procs += 1
        g = groups.setdefault(name, {"name": name, "count": 0, "cpu_percent": 0.0, "ram_bytes": 0})
        g["count"] += 1
        g["cpu_percent"] = round(g["cpu_percent"] + cpu, 2)
        g["ram_bytes"] += ram

    result["resources"] = {
        "process_count": total_procs,
        "cpu_percent": round(total_cpu, 2),
        "ram_bytes": total_ram,
        "groups": sorted(groups.values(), key=lambda x: x["ram_bytes"], reverse=True),
    }
    return result


# ---------------------------------------------------------------------------
# Verdant Mind v1.5 Telemetry Reader (Graceful Fallback, Zero Fabrication)
# ---------------------------------------------------------------------------

VERDANT_COUNTER_KEYS = (
    "experiences_collected",
    "lessons_validated",
    "skills_improved",
    "hypotheses_generated",
    "experiments_completed",
    "repeated_mistakes",
    "capability_changes",
    "rollbacks_count",
    "training_candidates",
    "unresolved_questions",
    "model_weight_changes_active",
)


def read_verdant_mind_deck(metrics_path: str | Path | None,
                           fallback_intensity: str = "creative",
                           fallback_profile: str = "creative_studio") -> dict[str, Any]:
    """Read verdant_metrics.json cleanly (v1.0 & v1.5 superset keys) with explicit fallback."""
    out: dict[str, Any] = {
        "available": False,
        "status": "unavailable",
        "schema_version": None,
        "sampled_at": _utc_now(),
        "learning_intensity": fallback_intensity,
        "active_profile": fallback_profile,
        "updated_at": None,
        "last_cycle_utc": None,
        "auto_weight_promotion_allowed": None,
        "reason": "verdant_metrics.json not found",
    }
    for key in VERDANT_COUNTER_KEYS:
        out[key] = None

    if not metrics_path:
        return out
    path = Path(metrics_path)
    if not path.is_file():
        return out
    try:
        with path.open("rb") as fh:
            raw = fh.read(65537)
        if len(raw) > 65536:
            out["reason"] = "verdant_metrics.json exceeds 64 KiB bound"
            return out
        doc = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError):
        out["reason"] = "verdant_metrics.json unreadable or invalid JSON"
        return out

    if not isinstance(doc, dict):
        out["reason"] = "verdant_metrics.json must be a JSON object"
        return out

    counters = doc.get("counters") if isinstance(doc.get("counters"), dict) else doc
    epistemic = doc.get("epistemic_separation") if isinstance(doc.get("epistemic_separation"), dict) else {}

    def _pick_int(*candidates: Any) -> int | None:
        for cand in candidates:
            val = _int_num(cand)
            if val is not None and val >= 0:
                return val
        return None

    fallback_sources: dict[str, list[Any]] = {
        "rollbacks_count": [doc.get("rollbacks_count"), counters.get("rollbacks_count"), epistemic.get("rolled_back_changes")],
        "training_candidates": [doc.get("training_candidates"), counters.get("training_candidates"), epistemic.get("training_candidates_gated_only")],
        "unresolved_questions": [doc.get("unresolved_questions"), counters.get("unresolved_questions"), doc.get("curiosity_open_gaps")],
        "model_weight_changes_active": [doc.get("model_weight_changes_active"), counters.get("model_weight_changes_active"), epistemic.get("model_weight_changes_active")],
    }

    any_found = False
    for key in VERDANT_COUNTER_KEYS:
        if key in fallback_sources:
            val = _pick_int(*fallback_sources[key])
        else:
            val = _pick_int(doc.get(key), counters.get(key) if counters is not doc else None)
        if val is not None:
            out[key] = val
            any_found = True

    auto_promo = doc.get("auto_weight_promotion_allowed")
    if not isinstance(auto_promo, bool):
        auto_promo = epistemic.get("auto_weight_promotion_allowed")
    if isinstance(auto_promo, bool):
        out["auto_weight_promotion_allowed"] = auto_promo

    schema_ver = _clean_text(doc.get("schema_version"), 48)
    if schema_ver:
        out["schema_version"] = schema_ver

    intensity = _clean_text(doc.get("learning_intensity"), 32)
    if intensity and intensity.lower() in VALID_LEARNING_INTENSITIES:
        out["learning_intensity"] = intensity.lower()
    profile = _clean_text(doc.get("active_profile"), 64)
    if profile:
        out["active_profile"] = profile
    last_cycle = _clean_text(
        doc.get("last_cycle_utc")
        or doc.get("updated_utc")
        or doc.get("updated_at")
        or doc.get("generated_at")
        or doc.get("sampled_at"),
        64,
    )
    out["last_cycle_utc"] = last_cycle
    out["updated_at"] = last_cycle
    out["available"] = any_found
    out["status"] = "ready" if any_found else "partial"
    out["reason"] = None if any_found else "No numeric Verdant Mind counters present yet"
    return out


# ---------------------------------------------------------------------------
# Live Verdant Vision (:8772) Loopback-Only Collector (Zero Secrets / Redacted)
# ---------------------------------------------------------------------------

def probe_verdant_vision(origin: str = DEFAULT_VISION_ORIGIN, timeout: float = VISION_PROBE_TIMEOUT_S) -> dict[str, Any]:
    """Non-blocking, loopback-only, proxy-free, redirect-refusing Verdant Vision probe.

    Bounded timeout <= 0.8s. Never exposes raw window titles, OCR text, screenshots,
    or credentials; extracts only redacted-safe app + state summaries.
    """
    bounded_timeout = min(VISION_PROBE_TIMEOUT_S, max(0.05, float(timeout)))
    now_iso = _utc_now()
    base: dict[str, Any] = {
        "available": False,
        "status": "offline",
        "origin": origin,
        "service": "verdant-vision",
        "version": None,
        "backend": None,
        "fps": None,
        "target_fps": None,
        "monitors_count": None,
        "redaction_guard_active": False,
        "currently_redacted": False,
        "redaction_count": 0,
        "zero_disk_screenshots": None,
        "read_only": None,
        "total_events": None,
        "session_events": None,
        "coalesced_events": None,
        "db_rows": None,
        "db_row_cap": 5000,
        "last_comprehension": {
            "app": None,
            "state": None,
            "event": None,
            "source": None,
            "redacted": False,
            "timestamp_utc": None,
            "summary": "Verdant Vision offline",
        },
        "idle_llm_calls": None,
        "qwen_calls_total": None,
        "vram_current_mb": None,
        "process_ram_mb": None,
        "uptime_s": None,
        "active_subscribers": 0,
        "probe_latency_ms": None,
        "sampled_at": now_iso,
        "error": None,
    }
    try:
        safe_origin = _validate_loopback_origin(origin)
        base["origin"] = safe_origin
    except ValueError as exc:
        base["error"] = str(exc)
        return base

    t_start = time.monotonic()
    if not _loopback_port_open(safe_origin, timeout=min(0.2, bounded_timeout)):
        base["probe_latency_ms"] = round((time.monotonic() - t_start) * 1000.0, 2)
        base["error"] = "vision service offline"
        return base

    h_code, health_doc, h_ms = _loopback_get_json(safe_origin, "/health", timeout=bounded_timeout, max_bytes=131072)
    if h_code != 200 or not isinstance(health_doc, dict):
        base["probe_latency_ms"] = round((time.monotonic() - t_start) * 1000.0, 2)
        base["error"] = "timeout_or_unreachable" if h_code == 0 else f"HTTP {h_code}"
        return base

    m_code, metrics_doc, _ = _loopback_get_json(safe_origin, "/metrics", timeout=bounded_timeout, max_bytes=262144)
    s_code, state_doc, _ = _loopback_get_json(safe_origin, "/v1/vision/current_state", timeout=bounded_timeout, max_bytes=262144)
    if s_code == 404:
        s_code, state_doc, _ = _loopback_get_json(safe_origin, "/state", timeout=bounded_timeout, max_bytes=262144)

    metrics_d = metrics_doc if (m_code == 200 and isinstance(metrics_doc, dict)) else {}
    state_d = state_doc if (s_code == 200 and isinstance(state_doc, dict)) else {}
    cap_stats = metrics_d.get("capture_stats") if isinstance(metrics_d.get("capture_stats"), dict) else {}
    mem_d = metrics_d.get("memory") if isinstance(metrics_d.get("memory"), dict) else {}
    tier3 = mem_d.get("tier3") if isinstance(mem_d.get("tier3"), dict) else {}
    qwen4_d = metrics_d.get("qwen4") if isinstance(metrics_d.get("qwen4"), dict) else {}
    red_layers = metrics_d.get("redactions_by_layer") if isinstance(metrics_d.get("redactions_by_layer"), dict) else {}

    global_stopped = bool(
        health_doc.get("global_stopped")
        or metrics_d.get("global_stopped")
        or state_d.get("global_stopped")
    )
    cap_running = cap_stats.get("running")
    if global_stopped or cap_running is False:
        v_status = "paused"
    elif str(health_doc.get("status") or "").strip().lower() in ("ok", "ready", "online"):
        v_status = "online"
    else:
        v_status = "paused"

    fps = _num(metrics_d.get("capture_fps"))
    if fps is None:
        fps = _num(cap_stats.get("actual_fps"))
    target_fps = _num(cap_stats.get("target_fps"))
    monitors = _int_num(cap_stats.get("monitor_count"))
    if monitors is None:
        monitors = _int_num(health_doc.get("monitors_count") or metrics_d.get("monitors_count"))

    db_rows = _int_num(tier3.get("total_session_events"))
    session_events = _int_num(tier3.get("session_events"))
    coalesced = _int_num(tier3.get("coalesced_events"))
    if coalesced is None:
        coalesced = _int_num(metrics_d.get("sqlite_coalesced_events"))
    db_row_cap = _int_num(tier3.get("max_session_events")) or 5000
    total_events = db_rows if db_rows is not None else session_events

    idle_llm = _int_num(metrics_d.get("idle_llm_calls"))
    if idle_llm is None:
        idle_llm = _int_num(qwen4_d.get("idle_llm_calls"))
    qwen_calls = _int_num(metrics_d.get("qwen4_call_count"))
    if qwen_calls is None:
        qwen_calls = _int_num(qwen4_d.get("qwen_calls_total"))

    redaction_count = _int_num(metrics_d.get("redaction_count"))
    if redaction_count is None:
        redaction_count = _int_num(cap_stats.get("redacted_frame_count")) or 0

    active_win = state_d.get("active_window") if isinstance(state_d.get("active_window"), dict) else {}
    last_ev = state_d.get("last_event") if isinstance(state_d.get("last_event"), dict) else {}
    is_redacted = bool(state_d.get("redacted") or last_ev.get("redacted") or active_win.get("redacted"))
    guard_active = bool(
        red_layers
        or health_doc.get("zero_disk_screenshots") is True
        or health_doc.get("read_only") is True
        or "redacted" in state_d
        or "redaction_count" in metrics_d
    )

    if is_redacted:
        comp = {
            "app": "[REDACTED]",
            "state": "redacted",
            "event": "sensitive_window_redacted",
            "source": "privacy_guard",
            "redacted": True,
            "timestamp_utc": _clean_text(last_ev.get("timestamp_utc") or state_d.get("timestamp_utc"), 64),
            "summary": "[REDACTED] · sensitive window protected",
        }
    else:
        # Redacted-safe summary ONLY: app name + state/event (NEVER raw window title or OCR text!)
        app_name = _clean_text(active_win.get("app_name") or last_ev.get("application"), 64)
        cur_state = _clean_text(state_d.get("state") or last_ev.get("current_state"), 48)
        ev_name = _clean_text(last_ev.get("event"), 48)
        ev_src = _clean_text(last_ev.get("source"), 48)
        ts_utc = _clean_text(last_ev.get("timestamp_utc") or state_d.get("timestamp_utc"), 64)
        if app_name and cur_state:
            summary = f"{app_name} · {cur_state}" + (f" ({ev_name})" if ev_name and ev_name != cur_state else "")
        elif app_name:
            summary = f"{app_name} · active"
        elif cur_state:
            summary = cur_state
        else:
            summary = "Monitoring desktop (no active window event)"
        comp = {
            "app": app_name,
            "state": cur_state,
            "event": ev_name,
            "source": ev_src,
            "redacted": False,
            "timestamp_utc": ts_utc,
            "summary": summary,
        }

    base.update({
        "available": True,
        "status": v_status,
        "service": _clean_text(health_doc.get("service") or metrics_d.get("service"), 48) or "verdant-vision",
        "version": _clean_text(health_doc.get("version"), 32),
        "backend": _clean_text(health_doc.get("backend") or cap_stats.get("backend") or metrics_d.get("backend"), 32),
        "fps": round(fps, 1) if fps is not None else None,
        "target_fps": round(target_fps, 1) if target_fps is not None else None,
        "monitors_count": monitors,
        "redaction_guard_active": guard_active,
        "currently_redacted": is_redacted,
        "redaction_count": redaction_count,
        "zero_disk_screenshots": bool(health_doc.get("zero_disk_screenshots")) if "zero_disk_screenshots" in health_doc else None,
        "read_only": bool(health_doc.get("read_only")) if "read_only" in health_doc else None,
        "total_events": total_events,
        "session_events": session_events,
        "coalesced_events": coalesced,
        "db_rows": db_rows,
        "db_row_cap": db_row_cap,
        "last_comprehension": comp,
        "idle_llm_calls": idle_llm,
        "qwen_calls_total": qwen_calls,
        "vram_current_mb": round(v, 2) if (v := _num(metrics_d.get("vram_current_mb"))) is not None else None,
        "process_ram_mb": round(r, 1) if (r := _num(metrics_d.get("process_ram_mb"))) is not None else None,
        "uptime_s": round(u, 1) if (u := _num(metrics_d.get("uptime_s"))) is not None else None,
        "active_subscribers": _int_num(metrics_d.get("active_subscribers") if "active_subscribers" in metrics_d else health_doc.get("active_subscribers")) or 0,
        "probe_latency_ms": round((time.monotonic() - t_start) * 1000.0, 2) if h_ms is not None else None,
        "error": None,
    })
    return base


# ---------------------------------------------------------------------------
# Fail-Closed Hardware Health Gate (VM-R4)
# ---------------------------------------------------------------------------

HARDWARE_HEALTH_PROVIDERS = (
    "Microsoft-Windows-WHEA-Logger",
    "nvlddmkm",
    "Display",
    "Microsoft-Windows-Kernel-Power",
)
HARDWARE_HEALTH_EVENT_IDS = {
    "Microsoft-Windows-WHEA-Logger": "all",
    "nvlddmkm": "all",
    "Display": [4101],
    "Microsoft-Windows-Kernel-Power": [41],
}


def evaluate_hardware_health(
    gpu_snap: dict[str, Any] | None,
    event_log_health: dict[str, Any] | None,
) -> dict[str, Any]:
    """Combine GPU inventory + Windows Event Log gate with strict fail-closed semantics.

    NEVER reports '0 faults / healthy' when event log query failed (nonzero rc, timeout,
    parse error) or when GPU inventory is missing/empty/errored.
    """
    now_iso = _utc_now()
    gpus = (gpu_snap or {}).get("gpus") if isinstance(gpu_snap, dict) else None
    gpu_err = (gpu_snap or {}).get("error") if isinstance(gpu_snap, dict) else "missing_gpu_snapshot"
    gpu_count = len(gpus) if isinstance(gpus, list) else 0
    if not isinstance(gpus, list) or gpu_count == 0 or gpu_err:
        gpu_status = "unavailable"
        gpu_reason = str(gpu_err or "GPU inventory missing or empty")
    else:
        gpu_status = "healthy"
        gpu_reason = None

    ev_in = event_log_health if isinstance(event_log_health, dict) else None
    if ev_in is None:
        ev = {
            "status": "unavailable",
            "healthy": False,
            "fail_closed": True,
            "window_start_utc": now_iso,
            "checked_at_utc": now_iso,
            "providers_checked": list(HARDWARE_HEALTH_PROVIDERS),
            "event_ids_checked": {k: (list(v) if isinstance(v, list) else v) for k, v in HARDWARE_HEALTH_EVENT_IDS.items()},
            "whea": None,
            "nvlddmkm": None,
            "display_4101": None,
            "kernel_power_41": None,
            "unexpected_restart": None,
            "total_faults": None,
            "rc": None,
            "error": "Event log health data unavailable",
        }
    else:
        ev = copy.deepcopy(ev_in)
        ev.setdefault("providers_checked", list(HARDWARE_HEALTH_PROVIDERS))
        ev.setdefault(
            "event_ids_checked",
            {k: (list(v) if isinstance(v, list) else v) for k, v in HARDWARE_HEALTH_EVENT_IDS.items()},
        )
        ev.setdefault("window_start_utc", now_iso)
        ev.setdefault("checked_at_utc", now_iso)
        # Fail closed if rc != 0, error present, or any required count missing
        counts_ok = all(
            isinstance(ev.get(k), int) and not isinstance(ev.get(k), bool) and ev.get(k) >= 0
            for k in ("whea", "nvlddmkm", "display_4101", "kernel_power_41")
        )
        rc_val = ev.get("rc")
        if (rc_val is not None and rc_val != 0) or ev.get("error") or not counts_ok:
            ev["healthy"] = False
            ev["fail_closed"] = True
            if ev.get("status") not in ("degraded", "unavailable"):
                ev["status"] = "unavailable"
            if not counts_ok:
                ev["total_faults"] = None
            ev["boot_window_faults"] = None
            ev["post_boot_runtime_faults"] = None
        else:
            total_f = int(ev["whea"]) + int(ev["nvlddmkm"]) + int(ev["display_4101"]) + int(ev["kernel_power_41"])
            ev["total_faults"] = total_f
            ev["healthy"] = total_f == 0
            ev["fail_closed"] = False
            ev["status"] = "healthy" if total_f == 0 else "degraded"

    if gpu_status == "healthy" and ev["status"] == "healthy" and ev.get("total_faults") == 0:
        overall = "healthy"
        healthy = True
        fail_closed = False
    elif ev["status"] == "unavailable" and gpu_status == "unavailable":
        overall = "unavailable"
        healthy = False
        fail_closed = True
    elif ev.get("fail_closed") or gpu_status != "healthy":
        overall = "unavailable" if (ev["status"] == "unavailable" and ev.get("total_faults") is None) else "degraded"
        healthy = False
        fail_closed = True
    else:
        overall = "degraded"
        healthy = False
        fail_closed = False

    return {
        "status": overall,
        "healthy": healthy,
        "fail_closed": fail_closed,
        "gpu_inventory_status": gpu_status,
        "gpu_inventory_error": gpu_reason,
        "gpu_count": gpu_count,
        "query_mode": ev.get("query_mode") or "xpath_utc",
        "window_start_utc": ev["window_start_utc"],
        "post_boot_cutoff_utc": ev.get("post_boot_cutoff_utc"),
        "providers_checked": list(ev["providers_checked"]),
        "event_ids_checked": copy.deepcopy(ev["event_ids_checked"]),
        "total_faults": ev.get("total_faults"),
        "boot_window_faults": ev.get("boot_window_faults"),
        "post_boot_runtime_faults": ev.get("post_boot_runtime_faults"),
        "event_log": ev,
    }


# ---------------------------------------------------------------------------
# Workstation Anomaly Monitors & Non-Intrusive Media/Gaming/Render Hooks
# ---------------------------------------------------------------------------

def read_passive_media_hooks(hooks_dir: str | Path | None) -> dict[str, Any]:
    """Read optional passive JSON hooks for gaming frametime, audio xruns, and render jobs.

    Never hooks system DLLs or interferes with apps; strictly passive file-feed readback.
    """
    hook_specs = {
        "gaming_frametime": ("gaming_frametime.json", ("fps_avg", "fps_1pct_low", "frametime_p99_ms", "stutter_count")),
        "audio_dropouts": ("audio_xruns.json", ("xrun_count", "buffer_underruns", "sample_rate_hz", "latency_ms")),
        "render_interruptions": ("render_status.json", ("engine", "state", "interrupted", "dropped_frames", "progress_pct")),
    }
    out: dict[str, Any] = {}
    base = Path(hooks_dir) if hooks_dir else None
    for name, (filename, fields) in hook_specs.items():
        entry: dict[str, Any] = {"status": "hook_ready_no_producer", "available": False, "data": {}}
        if base and (base / filename).is_file():
            try:
                raw = (base / filename).read_bytes()[:16384]
                doc = json.loads(raw.decode("utf-8-sig"))
                if isinstance(doc, dict):
                    ts = _num(doc.get("sampled_at_ms"))
                    fresh = ts is None or abs(time.time() * 1000.0 - ts) <= 30000.0
                    cleaned = {}
                    for f in fields:
                        v = doc.get(f)
                        if isinstance(v, (int, float, bool)):
                            cleaned[f] = v
                        elif isinstance(v, str):
                            cleaned[f] = _clean_text(v, 64)
                    entry = {
                        "status": "active" if fresh else "stale",
                        "available": fresh,
                        "sampled_at_ms": ts,
                        "data": cleaned,
                    }
            except (OSError, ValueError):
                entry["status"] = "error"
        out[name] = entry
    return out


class WorkstationAnomalyMonitor:
    """Passive anomaly detector across GPUs, CPU/RAM, PCIe, inference, leaks, and media hooks.

    NEVER kills unrelated user applications. Read-only observations only.
    """

    def __init__(self) -> None:
        self._prev_replays: dict[str, int] = {}
        self._prev_preemptions: dict[str, int] = {}

    def evaluate(
        self,
        gpus: list[dict[str, Any]] | None,
        hardware: dict[str, Any] | None,
        endpoints_deck: dict[str, Any] | None,
        ancilla_snapshot: dict[str, Any] | None = None,
        hooks_dir: str | Path | None = None,
        hardware_health: dict[str, Any] | None = None,
        gpu_inventory_error: str | None = None,
    ) -> dict[str, Any]:
        alerts: list[dict[str, Any]] = []
        now = _utc_now()
        fail_closed_status: str | None = None

        # 0. Fail-closed GPU inventory & Event Log Hardware Health Gate (VM-R4)
        gpu_list = gpus if isinstance(gpus, list) else []
        if not gpu_list or gpu_inventory_error:
            fail_closed_status = "unavailable"
            alerts.append({
                "category": "gpu_inventory_unavailable",
                "severity": "warning",
                "target": "gpu_inventory",
                "message": _clean_text(
                    gpu_inventory_error or "GPU inventory missing or empty (fail-closed; not reported healthy)",
                    160,
                ),
            })

        if isinstance(hardware_health, dict):
            ev = hardware_health.get("event_log") if isinstance(hardware_health.get("event_log"), dict) else {}
            hw_st = str(hardware_health.get("status") or "unavailable")
            if hw_st == "unavailable" or ev.get("fail_closed"):
                fail_closed_status = fail_closed_status or "unavailable"
                alerts.append({
                    "category": "hardware_event_gate_unavailable",
                    "severity": "warning",
                    "target": "windows_event_log",
                    "message": _clean_text(
                        ev.get("error") or "Windows hardware event log gate unavailable (fail-closed)",
                        160,
                    ),
                })
            elif hw_st == "degraded" and (ev.get("total_faults") or 0) > 0:
                fail_closed_status = "degraded"
                post_boot_f = ev.get("post_boot_runtime_faults")
                boot_win_f = ev.get("boot_window_faults")
                split_note = ""
                if (
                    isinstance(post_boot_f, int) and not isinstance(post_boot_f, bool)
                    and isinstance(boot_win_f, int) and not isinstance(boot_win_f, bool)
                ):
                    split_note = f" ({boot_win_f} boot-recovery <=120s, {post_boot_f} post-boot runtime)"
                sev = "warning" if (isinstance(post_boot_f, int) and not isinstance(post_boot_f, bool) and post_boot_f == 0) else "critical"
                alerts.append({
                    "category": "hardware_event_faults",
                    "severity": sev,
                    "target": "windows_event_log",
                    "message": (
                        f"Hardware event log faults detected since {ev.get('window_start_utc', '?')}: "
                        f"total={ev.get('total_faults')}{split_note} · "
                        f"WHEA={ev.get('whea')}, nvlddmkm={ev.get('nvlddmkm')}, "
                        f"Display4101={ev.get('display_4101')}, KP41={ev.get('kernel_power_41')}"
                    ),
                })

        # 1. Per-GPU temp / power / VRAM / PCIe link & replay checks
        for g in gpu_list:
            uid = g.get("uuid") or f"gpu-{g.get('index', 0)}"
            name = g.get("name") or uid
            temp = _num(g.get("temperature_c"))
            if temp is not None and temp >= 82.0:
                alerts.append({
                    "category": "gpu_thermal",
                    "severity": "critical" if temp >= 88.0 else "warning",
                    "target": uid,
                    "message": f"{name} temperature elevated ({temp:.1f} C)",
                })
            used = _num(g.get("vram_used_bytes"))
            total = _num(g.get("vram_total_bytes"))
            if used is not None and total and total > 0:
                pct = 100.0 * used / total
                if pct >= 92.0:
                    alerts.append({
                        "category": "gpu_vram_pressure",
                        "severity": "critical" if pct >= 97.0 else "warning",
                        "target": uid,
                        "message": f"{name} VRAM utilization high ({pct:.1f}%)",
                    })
            pw = _num(g.get("power_w"))
            plim = _num(g.get("power_limit_w"))
            if pw is not None and plim and plim > 0 and pw >= 0.98 * plim:
                alerts.append({
                    "category": "gpu_power_cap",
                    "severity": "info",
                    "target": uid,
                    "message": f"{name} near power limit ({pw:.1f} W / {plim:.1f} W)",
                })
            replays = _int_num(g.get("pcie_replays"))
            if replays is not None:
                prev = self._prev_replays.get(uid)
                self._prev_replays[uid] = replays
                if prev is not None and replays > prev:
                    alerts.append({
                        "category": "pcie_replays",
                        "severity": "warning",
                        "target": uid,
                        "message": f"{name} PCIe replay counter increased (+{replays - prev}, total {replays})",
                    })
            cur_w = _int_num(g.get("pcie_current_width"))
            max_w = _int_num(g.get("pcie_max_width"))
            util = _num(g.get("utilization_percent")) or 0.0
            if cur_w and max_w and cur_w < max_w and util >= 20.0:
                alerts.append({
                    "category": "pcie_link_width",
                    "severity": "info",
                    "target": uid,
                    "message": f"{name} active at PCIe x{cur_w} (card max x{max_w})",
                })

        # 2. CPU / RAM pressure
        hw = hardware or {}
        cpu_pct = _num(hw.get("cpu_active_percent"))
        ram_pct = _num(hw.get("ram_percent"))
        if cpu_pct is not None and cpu_pct >= 95.0:
            alerts.append({
                "category": "cpu_pressure",
                "severity": "warning",
                "target": "host_cpu",
                "message": f"Host CPU utilization saturated ({cpu_pct:.1f}%)",
            })
        if ram_pct is not None and ram_pct >= 88.0:
            alerts.append({
                "category": "ram_pressure",
                "severity": "critical" if ram_pct >= 94.0 else "warning",
                "target": "host_ram",
                "message": f"Host RAM pressure high ({ram_pct:.1f}%)",
            })

        # 3. Inference timeouts & preemptions
        for ep in (endpoints_deck or {}).get("endpoints") or []:
            ep_id = ep.get("id") or "endpoint"
            if ep.get("reachable"):
                ttft = _num(ep.get("ttft_s"))
                if ttft is not None and ttft >= 15.0:
                    alerts.append({
                        "category": "inference_timeout",
                        "severity": "warning",
                        "target": ep_id,
                        "message": f"{ep.get('label', ep_id)} high TTFT ({ttft:.1f} s)",
                    })
                preempt = _int_num(ep.get("preemptions"))
                if preempt is not None:
                    prev_p = self._prev_preemptions.get(ep_id)
                    self._prev_preemptions[ep_id] = preempt
                    if prev_p is not None and preempt > prev_p:
                        alerts.append({
                            "category": "inference_preemption",
                            "severity": "warning",
                            "target": ep_id,
                            "message": f"{ep.get('label', ep_id)} KV preemptions increased (+{preempt - prev_p})",
                        })

        # 4. Ancilla FlightRecorder memory leaks, livelocks & hung apps (non-destructive)
        if isinstance(ancilla_snapshot, dict):
            raw_anom = ancilla_snapshot.get("anomalies")
            if isinstance(raw_anom, dict):
                for leak in (raw_anom.get("leaks") or [])[:8]:
                    if isinstance(leak, dict):
                        alerts.append({
                            "category": "memory_leak",
                            "severity": "warning",
                            "target": str(leak.get("name") or leak.get("pid") or "process"),
                            "message": _clean_text(
                                f"Suspected memory leak in {leak.get('name', 'process')} (+{leak.get('net_mib', '?')} MiB)",
                                140,
                            ),
                        })
                for lock in (raw_anom.get("livelocks") or [])[:8]:
                    if isinstance(lock, dict):
                        alerts.append({
                            "category": "cpu_livelock",
                            "severity": "warning",
                            "target": str(lock.get("name") or lock.get("pid") or "process"),
                            "message": _clean_text(
                                f"CPU livelock in {lock.get('name', 'process')} ({lock.get('sustained_s', '?')}s)",
                                140,
                            ),
                        })
            elif isinstance(raw_anom, list):
                for anom in raw_anom[:16]:
                    if isinstance(anom, dict):
                        alerts.append({
                            "category": str(anom.get("kind") or "process_anomaly"),
                            "severity": str(anom.get("severity") or "warning"),
                            "target": str(anom.get("name") or anom.get("pid") or "process"),
                            "message": _clean_text(anom.get("detail") or anom.get("message") or "Process anomaly detected", 140),
                        })
            frozen = ancilla_snapshot.get("frozen_apps") or []
            if isinstance(frozen, list) and frozen:
                alerts.append({
                    "category": "hung_processes",
                    "severity": "warning",
                    "target": "windows_ui",
                    "message": f"{len(frozen)} unresponsive window(s) observed (no auto-kill)",
                })

        # 5. Passive non-intrusive hooks for gaming frametime / audio / render
        hooks = read_passive_media_hooks(hooks_dir)
        g_data = hooks["gaming_frametime"]["data"] if hooks["gaming_frametime"]["available"] else {}
        if _num(g_data.get("frametime_p99_ms")) is not None and float(g_data["frametime_p99_ms"]) >= 33.3:
            alerts.append({
                "category": "gaming_frametime",
                "severity": "warning",
                "target": "gaming_hook",
                "message": f"Gaming p99 frametime spike ({g_data['frametime_p99_ms']} ms)",
            })
        a_data = hooks["audio_dropouts"]["data"] if hooks["audio_dropouts"]["available"] else {}
        if (_int_num(a_data.get("xrun_count")) or 0) > 0 or (_int_num(a_data.get("buffer_underruns")) or 0) > 0:
            alerts.append({
                "category": "audio_dropouts",
                "severity": "warning",
                "target": "audio_hook",
                "message": f"Audio buffer underrun/xrun detected (xruns={a_data.get('xrun_count', 0)})",
            })
        r_data = hooks["render_interruptions"]["data"] if hooks["render_interruptions"]["available"] else {}
        if r_data.get("interrupted") is True:
            alerts.append({
                "category": "render_interruption",
                "severity": "warning",
                "target": "render_hook",
                "message": f"Render interruption reported by {r_data.get('engine', 'render hook')}",
            })

        if any(a["severity"] == "critical" for a in alerts):
            overall_status = "degraded"
        elif fail_closed_status == "degraded":
            overall_status = "degraded"
        elif fail_closed_status == "unavailable":
            overall_status = "unavailable"
        elif alerts:
            overall_status = "warning"
        else:
            overall_status = "healthy"

        out = {
            "sampled_at": now,
            "auto_kill_unrelated_apps": False,
            "alert_count": len(alerts),
            "status": overall_status,
            "fail_closed": bool(fail_closed_status),
            "alerts": alerts,
            "hooks": hooks,
        }
        if isinstance(hardware_health, dict):
            out["hardware_health"] = copy.deepcopy(hardware_health)
        return out


# ---------------------------------------------------------------------------
# 12-Step Transactional Profile Switcher & Workstation Manager
# ---------------------------------------------------------------------------

class WorkstationManager:
    """Owns workstation profiles, 12-step transactional switcher, and unified telemetry."""

    def __init__(
        self,
        data_dir: Path | str | None = None,
        config_path: Path | str | None = None,
        observer: Any = None,
        gpu_control: Any = None,
        ancilla: Any = None,
        gpu_reader: Callable[[], dict[str, Any]] | None = None,
        endpoint_prober: Callable[[list[dict[str, Any]]], dict[str, Any]] | None = None,
        smoke_checker: Callable[[dict[str, Any]], tuple[bool, str]] | None = None,
        engine_launcher: Callable[[dict[str, Any], dict[str, str]], int | None] | None = None,
        engine_stopper: Callable[[dict[str, Any]], tuple[bool, str]] | None = None,
        global_intake_sentinel_path: Path | str | None = None,
        replay_callback: Callable[[dict[str, Any], list[dict[str, Any]]], Any] | None = None,
        vision_prober: Callable[[str], dict[str, Any]] | None = None,
        event_log_reader: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir).resolve() if data_dir else (Path.cwd() / "data")
        self.observer = observer
        self.gpu_control = gpu_control
        self.ancilla = ancilla
        self.token = secrets.token_urlsafe(24)

        self._gpu_reader = gpu_reader or self._default_gpu_reader
        self._endpoint_prober = endpoint_prober or probe_inference_endpoints
        self._smoke_checker = smoke_checker or self._default_smoke_check
        self._engine_launcher = engine_launcher or self._default_engine_launch
        self._engine_stopper = engine_stopper or self._default_engine_stop
        self._replay_callback = replay_callback
        self._vision_prober = vision_prober or (lambda orig: probe_verdant_vision(orig, timeout=VISION_PROBE_TIMEOUT_S))
        self._event_log_reader = event_log_reader

        self.config, self.config_source = load_workstation_config(self.data_dir, config_path)
        self.checkpoint_dir = Path(self.config["checkpoint_dir"])
        if global_intake_sentinel_path is not None:
            self._global_sentinel_path = Path(global_intake_sentinel_path).expanduser().resolve()
        elif self.config.get("global_intake_sentinel_path"):
            self._global_sentinel_path = Path(str(self.config["global_intake_sentinel_path"])).expanduser().resolve()
        else:
            self._global_sentinel_path = default_global_intake_sentinel_path()

        self._lock = threading.Lock()
        self._tx_lock = threading.Lock()
        self._managed_pids: dict[str, dict[str, Any]] = {}  # endpoint_id -> {pid, created, exe}
        self._intake_paused = False
        self._switch_in_progress = False
        self._readiness_state = READINESS_READY
        self._readiness_detail = "Ready for profile transitions"
        self._active_tx: dict[str, Any] | None = None
        self._anomaly_monitor = WorkstationAnomalyMonitor()

        # Load persisted active profile / previous profile / learning intensity / intake pause
        default_prof = self.config.get("default_profile") or "creative_studio"
        if default_prof not in self.config["profiles"]:
            default_prof = next(iter(self.config["profiles"]))
        self.active_profile: str = default_prof
        self.previous_profile: str | None = None
        self.learning_intensity: str = self.config["profiles"][default_prof].get("learning_intensity", "creative")
        self._load_persisted_state()
        if self._intake_paused:
            self._readiness_state = "INTAKE_PAUSED"
            self._readiness_detail = "Persisted intake pause flag active; resolve or run rollback before switching"

        # Cached snapshots for fast UI polling without blocking every request
        self._cache_lock = threading.Lock()
        self._cached_endpoints: dict[str, Any] | None = None
        self._cached_endpoints_at = 0.0
        self._cached_agents: dict[str, Any] | None = None
        self._cached_agents_at = 0.0
        self._cached_vision: dict[str, Any] | None = None
        self._cached_vision_at = 0.0
        self._cached_event_health: dict[str, Any] | None = None
        self._cached_event_health_at = 0.0
        self._event_health_inflight = False

    def _state_file(self) -> Path:
        return self.checkpoint_dir / "active_state.json"

    def _journal_file(self) -> Path:
        return self.checkpoint_dir / "journal.json"

    def _intake_flag_file(self) -> Path:
        return self.checkpoint_dir / "intake_paused.json"

    def _global_intake_sentinel_file(self) -> Path:
        return self._global_sentinel_path

    def _write_global_intake_sentinel(
        self,
        *,
        tx_id: str,
        from_profile: str,
        to_profile: str,
        step: int,
        affected_engines: list[Any],
    ) -> str:
        """Atomically write shared cross-process intake-pause sentinel (VM-R2)."""
        now = _utc_now()
        payload = {
            "schema": SCHEMA_INTAKE_SENTINEL,
            "paused": True,
            "tx_id": tx_id,
            "pid": os.getpid(),
            "from_profile": from_profile,
            "to_profile": to_profile,
            "step": int(step),
            "affected_engines": [str(e) for e in affected_engines if e],
            "since_utc": now,
            "updated_utc": now,
        }
        return _atomic_write_json(self._global_sentinel_path, payload)

    def _clear_global_intake_sentinel(self) -> None:
        """Clear shared cross-process intake-pause sentinel atomically (VM-R2)."""
        try:
            self._global_sentinel_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _load_persisted_state(self) -> None:
        sf = self._state_file()
        if sf.is_file():
            try:
                doc = json.loads(sf.read_text(encoding="utf-8-sig"))
                if isinstance(doc, dict):
                    ap = doc.get("active_profile")
                    if isinstance(ap, str) and ap in self.config["profiles"]:
                        self.active_profile = ap
                    pp = doc.get("previous_profile")
                    if isinstance(pp, str) and pp in self.config["profiles"]:
                        self.previous_profile = pp
                    li = doc.get("learning_intensity")
                    if isinstance(li, str) and li in VALID_LEARNING_INTENSITIES:
                        self.learning_intensity = li
                    if doc.get("intake_paused") is True:
                        self._intake_paused = True
            except (OSError, ValueError):
                pass
        inf = self._intake_flag_file()
        if inf.is_file():
            try:
                flag_doc = json.loads(inf.read_text(encoding="utf-8-sig"))
                if isinstance(flag_doc, dict) and isinstance(flag_doc.get("paused"), bool):
                    self._intake_paused = flag_doc["paused"]
            except (OSError, ValueError):
                pass
        global_sentinel = read_global_intake_sentinel(self._global_sentinel_path)
        if global_sentinel.get("exists") and global_sentinel.get("paused"):
            self._intake_paused = True

    def start_background_probes(self) -> None:
        """Warm Windows Event Log & Vision caches on a daemon thread without blocking startup."""
        self._trigger_event_health_refresh()
        threading.Thread(
            target=self._warm_vision_cache,
            daemon=True,
            name="Deus-ws-vision-warm",
        ).start()

    def _warm_vision_cache(self) -> None:
        try:
            self._get_vision_cached(ttl=0.0)
        except Exception:
            pass

    def _default_event_log_reader(self) -> dict[str, Any]:
        from platform_review import query_hardware_event_health
        return query_hardware_event_health(since_boot=True, timeout_s=10.0)

    def _trigger_event_health_refresh(self) -> None:
        with self._cache_lock:
            if self._event_health_inflight:
                return
            self._event_health_inflight = True

        def _run() -> None:
            try:
                reader = self._event_log_reader or self._default_event_log_reader
                res = reader()
            except Exception as exc:
                res = {
                    "status": "unavailable",
                    "healthy": False,
                    "fail_closed": True,
                    "window_start_utc": _utc_now(),
                    "checked_at_utc": _utc_now(),
                    "providers_checked": list(HARDWARE_HEALTH_PROVIDERS),
                    "event_ids_checked": {k: (list(v) if isinstance(v, list) else v) for k, v in HARDWARE_HEALTH_EVENT_IDS.items()},
                    "whea": None,
                    "nvlddmkm": None,
                    "display_4101": None,
                    "kernel_power_41": None,
                    "unexpected_restart": None,
                    "total_faults": None,
                    "rc": None,
                    "error": f"Event log reader exception: {type(exc).__name__}",
                }
            finally:
                with self._cache_lock:
                    self._cached_event_health = res if isinstance(res, dict) else None
                    self._cached_event_health_at = time.monotonic()
                    self._event_health_inflight = False

        threading.Thread(target=_run, daemon=True, name="Deus-ws-evlog").start()

    def _get_event_health_cached(self, ttl: float = 120.0) -> dict[str, Any]:
        if self._event_log_reader is not None:
            # Injected fast/deterministic reader (e.g. unit tests) runs synchronously
            now = time.monotonic()
            with self._cache_lock:
                if self._cached_event_health is not None and (now - self._cached_event_health_at) < ttl:
                    return copy.deepcopy(self._cached_event_health)
            try:
                fresh = self._event_log_reader()
            except Exception as exc:
                fresh = {
                    "status": "unavailable",
                    "healthy": False,
                    "fail_closed": True,
                    "window_start_utc": _utc_now(),
                    "checked_at_utc": _utc_now(),
                    "providers_checked": list(HARDWARE_HEALTH_PROVIDERS),
                    "event_ids_checked": {k: (list(v) if isinstance(v, list) else v) for k, v in HARDWARE_HEALTH_EVENT_IDS.items()},
                    "whea": None,
                    "nvlddmkm": None,
                    "display_4101": None,
                    "kernel_power_41": None,
                    "unexpected_restart": None,
                    "total_faults": None,
                    "rc": None,
                    "error": f"Event log reader exception: {type(exc).__name__}",
                }
            with self._cache_lock:
                self._cached_event_health = fresh if isinstance(fresh, dict) else None
                self._cached_event_health_at = now
            return copy.deepcopy(fresh) if isinstance(fresh, dict) else {}

        now = time.monotonic()
        with self._cache_lock:
            cached = copy.deepcopy(self._cached_event_health) if self._cached_event_health is not None else None
            stale = cached is None or (now - self._cached_event_health_at) >= ttl
        if stale:
            self._trigger_event_health_refresh()
        if cached is not None:
            return cached
        # Fail closed while first background Event Log check is still in flight
        return {
            "status": "unavailable",
            "healthy": False,
            "fail_closed": True,
            "window_start_utc": _utc_now(),
            "checked_at_utc": _utc_now(),
            "providers_checked": list(HARDWARE_HEALTH_PROVIDERS),
            "event_ids_checked": {k: (list(v) if isinstance(v, list) else v) for k, v in HARDWARE_HEALTH_EVENT_IDS.items()},
            "whea": None,
            "nvlddmkm": None,
            "display_4101": None,
            "kernel_power_41": None,
            "unexpected_restart": None,
            "total_faults": None,
            "rc": None,
            "error": "Initial Windows Event Log health check in progress",
        }

    def _get_vision_cached(self, ttl: float = 2.0) -> dict[str, Any]:
        now = time.monotonic()
        with self._cache_lock:
            if self._cached_vision is not None:
                eff_ttl = ttl if self._cached_vision.get("available") else min(ttl, 0.4)
                if (now - self._cached_vision_at) < eff_ttl:
                    return copy.deepcopy(self._cached_vision)
        origin = str(self.config.get("vision_origin") or DEFAULT_VISION_ORIGIN)
        fresh = self._vision_prober(origin)
        with self._cache_lock:
            self._cached_vision = fresh
            self._cached_vision_at = now
        return copy.deepcopy(fresh)

    def _persist_active_state(self) -> None:
        payload = {
            "schema": SCHEMA_PROFILES,
            "updated_at": _utc_now(),
            "active_profile": self.active_profile,
            "previous_profile": self.previous_profile,
            "learning_intensity": self.learning_intensity,
            "intake_paused": self._intake_paused,
        }
        _atomic_write_json(self._state_file(), payload)

    def _read_journal_doc(self) -> dict[str, Any]:
        jf = self._journal_file()
        if jf.is_file():
            try:
                doc = json.loads(jf.read_text(encoding="utf-8-sig"))
                if isinstance(doc, dict) and isinstance(doc.get("transactions"), list):
                    return doc
            except (OSError, ValueError):
                pass
        return {"schema": SCHEMA_JOURNAL, "transactions": []}

    def _record_journal(self, tx: dict[str, Any]) -> None:
        doc = self._read_journal_doc()
        txs = [t for t in doc["transactions"] if t.get("tx_id") != tx.get("tx_id")]
        txs.append(copy.deepcopy(tx))
        doc["transactions"] = txs[-50:]
        doc["updated_at"] = _utc_now()
        _atomic_write_json(self._journal_file(), doc)
        _atomic_write_json(self.checkpoint_dir / f"tx_{tx['tx_id']}.json", tx)

    def _default_gpu_reader(self) -> dict[str, Any]:
        if self.observer is not None:
            try:
                snap = self.observer.snapshot()
                hw = snap.get("hardware") or {}
                raw_gpus = hw.get("gpus") if isinstance(hw.get("gpus"), list) and hw["gpus"] else ((hw.get("gpu") or {}).get("gpus") if isinstance((hw.get("gpu") or {}).get("gpus"), list) else [])
                if raw_gpus:
                    gpus_copy = copy.deepcopy(raw_gpus)
                    compute = [g for g in gpus_copy if not g.get("inventory_only")]
                    others = [g for g in gpus_copy if g.get("inventory_only")]
                    return {
                        "available": bool(compute),
                        "sampled_at": (hw.get("gpu") or {}).get("sampled_at") or _utc_now(),
                        "device_count": len(compute),
                        "other_count": len(others),
                        "gpus": compute,
                        "other_devices": others,
                        "by_uuid": {g["uuid"]: copy.deepcopy(g) for g in compute if g.get("uuid")},
                    }
            except Exception:
                pass
        if self.gpu_control is not None:
            try:
                snap = self.gpu_control.snapshot()
                gpus = snap.get("gpus") or []
                others = snap.get("other_devices") or []
                if gpus or others:
                    return {
                        "available": bool(gpus),
                        "sampled_at": _utc_now(),
                        "device_count": len(gpus),
                        "other_count": len(others),
                        "gpus": copy.deepcopy(gpus),
                        "other_devices": copy.deepcopy(others),
                        "by_uuid": {g["uuid"]: copy.deepcopy(g) for g in gpus if g.get("uuid")},
                    }
            except Exception:
                pass
        try:
            from portable_gpu import read_all_gpus
            res = read_all_gpus(include_other=True)
            if res.get("available") or res.get("gpus"):
                all_g = list(res.get("gpus") or [])
                compute = [g for g in all_g if not g.get("inventory_only")]
                others = [g for g in all_g if g.get("inventory_only")]
                return {**res, "gpus": compute, "other_devices": others, "device_count": len(compute), "other_count": len(others)}
        except Exception:
            pass
        from telemetry import query_gpus
        res = query_gpus(include_other=True)
        all_g = list(res.get("gpus") or [])
        compute = [g for g in all_g if not g.get("inventory_only")]
        others = [g for g in all_g if g.get("inventory_only")]
        return {**res, "gpus": compute, "other_devices": others, "device_count": len(compute), "other_count": len(others)}

    def _resolve_gpu_uuid(self, role: str | None, explicit_uuid: str | None, live_gpus: list[dict[str, Any]]) -> str | None:
        if explicit_uuid:
            return explicit_uuid
        if role:
            cfg_gpu = (self.config.get("gpus") or {}).get(role) or {}
            if cfg_gpu.get("uuid"):
                return str(cfg_gpu["uuid"])
            # Fallback to deterministic name match or index if unconfigured portable install
            want_name = str(cfg_gpu.get("name_contains") or "").lower()
            if want_name:
                for g in live_gpus:
                    if want_name in str(g.get("name") or "").lower() and g.get("uuid"):
                        return str(g["uuid"])
            if role == "primary" and live_gpus:
                return live_gpus[0].get("uuid")
            if role == "secondary" and len(live_gpus) > 1:
                return live_gpus[1].get("uuid")
        return None

    def _endpoint_by_id(self, endpoint_id: str) -> dict[str, Any] | None:
        for ep in self.config.get("endpoints") or []:
            if ep.get("id") == endpoint_id:
                return ep
        return None

    def _default_engine_stop(self, engine_cfg: dict[str, Any]) -> tuple[bool, str]:
        """Safely terminate ONLY an explicitly tracked managed engine PID.

        NEVER touches unrelated user apps, browsers, games, DAWs, or unmanaged processes.
        """
        ep_id = str(engine_cfg.get("endpoint_id") or "")
        tracked = self._managed_pids.get(ep_id)
        if tracked is None and engine_cfg.get("managed_pid_file"):
            pfile = Path(engine_cfg["managed_pid_file"])
            if pfile.is_file():
                try:
                    tracked = json.loads(pfile.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError):
                    tracked = None
        if not tracked or not isinstance(tracked.get("pid"), int):
            return True, f"No managed engine PID tracked for {ep_id}; unmanaged processes untouched"
        pid = tracked["pid"]
        expected_created = tracked.get("created")
        if pid <= 4 or pid == os.getpid():
            return False, f"Refused unsafe PID {pid}"
        try:
            proc = psutil.Process(pid)
            exe_name = Path(proc.exe()).name.lower()
            if exe_name not in MANAGED_ENGINE_BINARIES:
                return False, f"Refused stop: PID {pid} ({exe_name}) is not an allowlisted inference engine"
            if expected_created is not None and abs(proc.create_time() - float(expected_created)) > 1.0:
                return True, f"Tracked PID {pid} already recycled; untouched"
            proc.terminate()
            try:
                proc.wait(timeout=8.0)
            except psutil.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3.0)
            self._managed_pids.pop(ep_id, None)
            return True, f"Managed engine {exe_name} (PID {pid}) stopped cleanly"
        except psutil.NoSuchProcess:
            self._managed_pids.pop(ep_id, None)
            return True, f"Managed engine PID {pid} already exited"
        except psutil.Error as exc:
            return False, f"Failed stopping managed PID {pid}: {type(exc).__name__}"

    def _default_engine_launch(self, engine_cfg: dict[str, Any], gpu_env: dict[str, str]) -> int | None:
        """Start a configured managed engine with UUID-pinned env (only if launch_cmd configured)."""
        cmd = engine_cfg.get("launch_cmd")
        if not cmd or not isinstance(cmd, list) or not all(isinstance(x, str) for x in cmd):
            return None
        exe_name = Path(cmd[0]).name.lower()
        if exe_name not in MANAGED_ENGINE_BINARIES:
            raise ValueError(f"Refusing non-allowlisted engine executable: {exe_name}")
        env = {**os.environ, **gpu_env}
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            close_fds=True,
        )
        p = psutil.Process(proc.pid)
        rec = {"pid": proc.pid, "created": p.create_time(), "exe": exe_name, "started_at": _utc_now()}
        ep_id = str(engine_cfg.get("endpoint_id") or "")
        self._managed_pids[ep_id] = rec
        if engine_cfg.get("managed_pid_file"):
            _atomic_write_json(Path(engine_cfg["managed_pid_file"]), rec)
        return proc.pid

    def _evaluate_engine_readiness(self, engine_cfg: dict[str, Any]) -> dict[str, Any]:
        """Bounded readiness polling (/health with /v1/models fallback) + optional smoke probe.

        Hardening fix (VM-R1): Separate explicit states STARTING, READY, DEGRADED, FAILED.
        NEVER collapse HTTP 503 or loading optional engines into READY.
        """
        ep = self._endpoint_by_id(str(engine_cfg.get("endpoint_id") or ""))
        if not ep:
            return {
                "ok": True,
                "readiness": READINESS_READY,
                "http_status": 0,
                "polls": 0,
                "waited_s": 0.0,
                "probe_path": None,
                "detail": "No endpoint bound",
            }
        origin = ep["origin"]
        health_path = str(engine_cfg.get("health_path") or ("/api/tags" if ep.get("kind") == "ollama" else "/health"))
        fallback_models_path = str(engine_cfg.get("models_path") or "/v1/models")
        timeout_raw = _num(engine_cfg.get("ready_timeout_s"))
        if timeout_raw is None or timeout_raw <= 0:
            timeout_raw = _num(self.config.get("ready_timeout_s")) or DEFAULT_READY_TIMEOUT_S
        ready_timeout_s = max(0.05, float(timeout_raw))
        poll_raw = _num(engine_cfg.get("ready_poll_interval_s"))
        if poll_raw is None or poll_raw <= 0:
            poll_raw = _num(self.config.get("ready_poll_interval_s")) or DEFAULT_READY_POLL_INTERVAL_S
        poll_interval_s = max(0.01, min(2.0, float(poll_raw)))

        required = bool(engine_cfg.get("required", False))
        launched = bool(engine_cfg.get("_launched_in_step8") or engine_cfg.get("launch_cmd"))
        optional_timeout_mode = str(engine_cfg.get("optional_timeout_mode") or "rollback").strip().lower()
        started = time.monotonic()
        deadline = started + ready_timeout_s
        polls = 0
        last_code = 0
        last_doc: Any = None
        last_path = health_path
        saw_loading = False

        while True:
            polls += 1
            remaining = max(0.05, deadline - time.monotonic())
            probe_path = health_path
            code, doc, elapsed = _loopback_get_json(origin, health_path, timeout=min(2.0, remaining))
            if code == 404 and ep.get("kind") != "ollama" and fallback_models_path and fallback_models_path != health_path:
                m_code, m_doc, m_elapsed = _loopback_get_json(origin, fallback_models_path, timeout=min(2.0, remaining))
                if m_code:
                    code, doc, elapsed = m_code, m_doc, m_elapsed
                    probe_path = fallback_models_path
            last_code, last_doc, last_path = code, doc, probe_path
            doc_loading = isinstance(doc, dict) and (
                doc.get("loading") is True
                or str(doc.get("status") or "").strip().lower() in ("loading", "loading model", "starting")
            )
            models_ready = (
                probe_path == fallback_models_path
                and code == 200
                and isinstance(doc, dict)
                and isinstance(doc.get("data"), list)
                and len(doc["data"]) > 0
            )
            health_ready = (probe_path != fallback_models_path and code == 200 and not doc_loading)

            if health_ready or models_ready:
                waited = round(time.monotonic() - started, 2)
                if engine_cfg.get("smoke_check"):
                    smoke_path = str(engine_cfg.get("smoke_path") or "/v1/chat/completions")
                    model_name = str(engine_cfg.get("model") or (doc.get("model") if isinstance(doc, dict) else "") or "default")
                    if model_name == "default" and models_ready and isinstance(doc["data"][0], dict):
                        model_name = str(doc["data"][0].get("id") or "default")
                    payload = {
                        "model": model_name,
                        "messages": [{"role": "user", "content": "Reply OK"}],
                        "max_tokens": 4,
                        "temperature": 0.0,
                    }
                    s_code, _, s_ms = _loopback_post_json(origin, smoke_path, payload, timeout=8.0)
                    if s_code != 200:
                        return {
                            "ok": False,
                            "readiness": READINESS_FAILED,
                            "http_status": s_code,
                            "polls": polls,
                            "waited_s": waited,
                            "probe_path": smoke_path,
                            "detail": f"Live inference smoke check failed on {ep['id']} (HTTP {s_code})",
                        }
                    return {
                        "ok": True,
                        "readiness": READINESS_READY,
                        "http_status": 200,
                        "polls": polls,
                        "waited_s": waited,
                        "probe_path": probe_path,
                        "detail": f"Ready (HTTP 200 via {probe_path} after {polls} poll(s), {waited}s; health {elapsed} ms) & live smoke ({s_ms} ms) passed on {ep['id']}",
                    }
                return {
                    "ok": True,
                    "readiness": READINESS_READY,
                    "http_status": 200,
                    "polls": polls,
                    "waited_s": waited,
                    "probe_path": probe_path,
                    "detail": f"Ready (HTTP 200 via {probe_path} after {polls} poll(s), {waited}s; health {elapsed} ms) on {ep['id']}",
                }

            if code == 503 or (code == 200 and doc_loading) or (probe_path == fallback_models_path and code == 200 and not models_ready):
                saw_loading = True
            elif code == 0 and not required and not launched and not saw_loading:
                # Truly unlaunched passive config-bound optional endpoint with closed port:
                # never claim READY; report DEGRADED truthfully.
                return {
                    "ok": True,
                    "readiness": READINESS_DEGRADED,
                    "http_status": 0,
                    "polls": polls,
                    "waited_s": round(time.monotonic() - started, 2),
                    "probe_path": probe_path,
                    "passive_offline": True,
                    "detail": f"Optional endpoint {ep['id']} offline (passive config-bound, no managed launch; degraded)",
                }

            now = time.monotonic()
            if now >= deadline:
                waited = round(now - started, 2)
                if saw_loading or last_code == 503:
                    allow_degraded = (not required) and optional_timeout_mode == "degraded"
                    return {
                        "ok": allow_degraded,
                        "readiness": READINESS_STARTING,
                        "http_status": last_code,
                        "polls": polls,
                        "waited_s": waited,
                        "probe_path": last_path,
                        "detail": (
                            f"Endpoint {ep['id']} still starting/loading (HTTP {last_code}) after {waited}s "
                            f"({polls} poll(s), ready_timeout_s={ready_timeout_s:.1f}s)"
                        ),
                    }
                allow_degraded = (not required) and optional_timeout_mode == "degraded"
                return {
                    "ok": allow_degraded,
                    "readiness": READINESS_DEGRADED if allow_degraded else READINESS_FAILED,
                    "http_status": last_code,
                    "polls": polls,
                    "waited_s": waited,
                    "probe_path": last_path,
                    "detail": (
                        f"Endpoint {ep['id']} failed readiness check ({last_path} -> HTTP {last_code}) "
                        f"after {waited}s ({polls} poll(s), ready_timeout_s={ready_timeout_s:.1f}s)"
                    ),
                }
            time.sleep(min(poll_interval_s, max(0.01, deadline - time.monotonic())))

    def _default_smoke_check(self, engine_cfg: dict[str, Any]) -> tuple[bool, str]:
        res = self._evaluate_engine_readiness(engine_cfg)
        return bool(res["ok"]), str(res["detail"])

    def readiness_status(self, endpoints_deck: dict[str, Any] | None = None) -> dict[str, Any]:
        """Expose explicit VM-R1 readiness states (STARTING, READY, DEGRADED, FAILED) & VM-R2 pause state."""
        eps = (endpoints_deck or {}).get("endpoints") or []
        active_spec = self.config.get("profiles", {}).get(self.active_profile) or {}
        active_engs = active_spec.get("engines") or []
        active_ids = {e.get("endpoint_id") for e in active_engs if e.get("endpoint_id")}
        required_ids = {e.get("endpoint_id") for e in active_engs if e.get("endpoint_id") and e.get("required")}

        per_endpoint: dict[str, str] = {}
        ready_n = 0
        starting_n = 0
        degraded_n = 0
        failed_n = 0
        offline_n = 0
        active_starting = 0
        active_degraded = 0
        active_failed = 0
        active_ready = 0

        for e in eps:
            ep_id = str(e.get("id") or "")
            raw_st = e.get("readiness_state")
            if e.get("loading") or e.get("http_status") == 503 or raw_st == READINESS_STARTING:
                st = READINESS_STARTING
                starting_n += 1
            elif e.get("reachable") and e.get("loaded"):
                st = READINESS_READY
                ready_n += 1
            elif raw_st == READINESS_FAILED or (e.get("http_status") or 0) >= 500:
                st = READINESS_FAILED
                failed_n += 1
            elif e.get("reachable"):
                st = READINESS_DEGRADED
                degraded_n += 1
            else:
                st = "OFFLINE"
                offline_n += 1
            if ep_id:
                per_endpoint[ep_id] = st
            if ep_id in active_ids:
                if st == READINESS_STARTING:
                    active_starting += 1
                elif st == READINESS_READY:
                    active_ready += 1
                elif st == READINESS_FAILED or (ep_id in required_ids and st != READINESS_READY):
                    active_failed += 1
                else:
                    active_degraded += 1

        global_sentinel = read_global_intake_sentinel(self._global_sentinel_path)
        paused_any = bool(self._intake_paused or global_sentinel.get("paused"))

        if self._switch_in_progress:
            state = self._readiness_state if self._readiness_state in ("SWITCHING", READINESS_STARTING) else "SWITCHING"
            canonical = READINESS_STARTING
            detail = self._readiness_detail or "Transactional profile switch in progress"
        elif paused_any:
            state = "INTAKE_PAUSED"
            canonical = READINESS_DEGRADED
            detail = "Workstation intake is paused; switch requests are blocked until pause clears or rollback completes"
        elif self._readiness_state == READINESS_FAILED:
            state = READINESS_FAILED
            canonical = READINESS_FAILED
            detail = self._readiness_detail
        elif active_starting > 0 or starting_n > 0:
            # Never collapse HTTP 503 / loading optional engines into READY (VM-R1)
            state = READINESS_STARTING
            canonical = READINESS_STARTING
            detail = f"{max(active_starting, starting_n)} inference endpoint(s) still starting/loading (HTTP 503)"
        elif active_failed > 0:
            state = READINESS_FAILED
            canonical = READINESS_FAILED
            detail = f"{active_failed} required or active inference endpoint(s) failed"
        elif eps and active_ids and active_degraded > 0:
            state = READINESS_DEGRADED
            canonical = READINESS_DEGRADED
            detail = f"{active_degraded} active-profile optional endpoint(s) offline or degraded ({active_ready}/{len(active_ids)} ready)"
        elif self._readiness_state in (READINESS_STARTING, READINESS_DEGRADED) and not (eps and active_ids and active_ready == len(active_ids)):
            state = self._readiness_state
            canonical = self._readiness_state
            detail = self._readiness_detail
        else:
            state = READINESS_READY
            canonical = READINESS_READY
            detail = f"Ready ({ready_n} loaded, {offline_n} offline)" if eps else self._readiness_detail

        return {
            "state": state,
            "canonical_state": canonical,
            "allowed_states": list(READINESS_STATES),
            "intake_paused": paused_any,
            "global_intake_paused": bool(global_sentinel.get("paused")),
            "global_intake_sentinel_path": str(self._global_sentinel_path),
            "switch_in_progress": bool(self._switch_in_progress),
            "active_tx_id": self._active_tx.get("tx_id") if isinstance(self._active_tx, dict) else None,
            "active_profile": self.active_profile,
            "engines_ready": ready_n,
            "engines_starting": starting_n,
            "engines_loading": starting_n,
            "engines_degraded": degraded_n,
            "engines_failed": failed_n,
            "engines_offline": offline_n,
            "per_endpoint": per_endpoint,
            "detail": detail,
        }

    def set_learning_intensity(self, intensity: str) -> dict[str, Any]:
        clean = str(intensity or "").strip().lower()
        if clean not in VALID_LEARNING_INTENSITIES:
            raise ValueError(f"intensity must be one of {sorted(VALID_LEARNING_INTENSITIES)}")
        with self._lock:
            self.learning_intensity = clean
            self._persist_active_state()
        return {"ok": True, "learning_intensity": clean, "active_profile": self.active_profile}

    def switch_profile(
        self,
        target_profile: str,
        *,
        acknowledge_switch: bool = False,
        dry_run: bool = False,
        reason: str = "user_request",
        allow_when_paused: bool = False,
        replay_callback: Callable[[dict[str, Any], list[dict[str, Any]]], Any] | None = None,
        checkpoint_replay: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute the exact 12-step transactional profile switch with automatic rollback."""
        if acknowledge_switch is not True:
            raise ValueError("Explicit acknowledge_switch=True is required to switch workstation profile")
        if target_profile not in self.config["profiles"]:
            raise ValueError(f"Unknown workstation profile: {target_profile!r}")
        if not self._tx_lock.acquire(blocking=False):
            raise IntakePausedError("Workstation intake is paused: a profile switch transaction is already in progress")
        global_sentinel = read_global_intake_sentinel(self._global_sentinel_path)
        if (self._intake_paused or global_sentinel.get("paused")) and not allow_when_paused:
            self._tx_lock.release()
            raise IntakePausedError(
                "Workstation intake is paused; new profile switches are blocked until readiness clears or rollback runs"
            )
        self._switch_in_progress = True
        self._readiness_state = "SWITCHING"
        self._readiness_detail = f"Switching {self.active_profile} -> {target_profile}"

        tx_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid_mod.uuid4().hex[:8]
        prev_profile_id = self.active_profile
        prev_intensity = self.learning_intensity
        prev_spec = copy.deepcopy(self.config["profiles"][prev_profile_id])
        target_spec = copy.deepcopy(self.config["profiles"][target_profile])

        tx: dict[str, Any] = {
            "tx_id": tx_id,
            "schema": SCHEMA_JOURNAL,
            "started_at": _utc_now(),
            "finished_at": None,
            "from_profile": prev_profile_id,
            "to_profile": target_profile,
            "dry_run": bool(dry_run),
            "reason": _clean_text(reason, 80) or "user_request",
            "status": "RUNNING",
            "rollback_triggered": False,
            "rollback_status": None,
            "error": None,
            "checkpoint_path": None,
            "checkpoint_sha256": None,
            "gpu_bindings": {},
            "steps": [
                {
                    "step": num,
                    "name": name,
                    "label": label,
                    "status": "pending",
                    "started_at": None,
                    "finished_at": None,
                    "duration_ms": None,
                    "detail": None,
                }
                for num, name, label in STEP_NAMES
            ],
        }
        self._active_tx = tx

        def _run_step(step_num: int, fn: Callable[[], dict[str, Any] | str]) -> Any:
            rec = tx["steps"][step_num - 1]
            rec["status"] = "running"
            rec["started_at"] = _utc_now()
            t0 = time.monotonic()
            self._record_journal(tx)
            try:
                detail = fn()
                rec["status"] = "completed"
                rec["detail"] = detail
                return detail
            except Exception as exc:
                rec["status"] = "failed"
                rec["detail"] = str(exc)
                raise
            finally:
                rec["finished_at"] = _utc_now()
                rec["duration_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
                self._record_journal(tx)

        saved_objectives: dict[str, Any] = {}
        checkpoint_doc: dict[str, Any] = {}
        target_bindings: dict[str, dict[str, Any]] = {}
        launched_target_engines: list[dict[str, Any]] = []
        step9_readiness = READINESS_READY
        step9_ready_endpoints: list[dict[str, Any]] = []

        try:
            self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
            (self.checkpoint_dir / "checkpoints").mkdir(parents=True, exist_ok=True)

            # STEP 1: Stop accepting new assignments on affected engines & write global sentinel (VM-R2)
            def step_1():
                self._intake_paused = True
                affected = [e.get("endpoint_id") for e in prev_spec.get("engines", [])]
                _atomic_write_json(self._intake_flag_file(), {
                    "paused": True,
                    "tx_id": tx_id,
                    "since": _utc_now(),
                    "from_profile": prev_profile_id,
                    "to_profile": target_profile,
                })
                sentinel_sha = self._write_global_intake_sentinel(
                    tx_id=tx_id,
                    from_profile=prev_profile_id,
                    to_profile=target_profile,
                    step=1,
                    affected_engines=affected,
                )
                return {
                    "intake_paused": True,
                    "affected_engines": affected,
                    "global_sentinel_path": str(self._global_sentinel_path),
                    "global_sentinel_sha256": sentinel_sha,
                }
            _run_step(1, step_1)

            # STEP 2: Drain active inference requests (bounded timeout polling /slots & /health)
            def step_2():
                affected_ids = {e.get("endpoint_id") for e in prev_spec.get("engines", []) if e.get("endpoint_id")}
                affected_eps = [ep for ep in self.config.get("endpoints", []) if ep.get("id") in affected_ids]
                max_timeout = max((float(e.get("drain_timeout_s", 5.0)) for e in prev_spec.get("engines", [])), default=5.0)
                if dry_run:
                    max_timeout = min(max_timeout, 0.5)
                deadline = time.monotonic() + max_timeout
                polls = 0
                remaining = 0
                while True:
                    polls += 1
                    snap = self._endpoint_prober(affected_eps) if affected_eps else {"endpoints": [], "active_lanes_total": 0}
                    remaining = int(snap.get("active_lanes_total") or 0)
                    if remaining == 0 or time.monotonic() >= deadline:
                        break
                    time.sleep(min(0.25, max(0.02, deadline - time.monotonic())))
                if remaining > 0 and not dry_run:
                    raise RuntimeError(f"Drain timed out with {remaining} active inference lane(s) still running")
                return {"drained": remaining == 0, "remaining_active_lanes": remaining, "polls": polls}
            _run_step(2, step_2)

            # STEP 3: Save unfinished agent objectives (strictly read-only ?mode=ro snapshot)
            def step_3():
                nonlocal saved_objectives
                agents = read_agents_deck(self.config.get("kanban_db_path"), self.config.get("a2a_dir"))
                saved_objectives = {
                    "captured_at": _utc_now(),
                    "read_only": True,
                    "kanban_available": agents["kanban_available"],
                    "counts": agents["counts"],
                    "unfinished_tasks": [
                        t for t in agents["active_tasks"]
                        if str(t.get("status") or "").lower() in ("running", "in_progress", "ready", "blocked")
                    ],
                    "a2a": agents["a2a"],
                }
                return {
                    "saved_unfinished_count": len(saved_objectives["unfinished_tasks"]),
                    "kanban_available": agents["kanban_available"],
                    "read_only": True,
                }
            _run_step(3, step_3)

            # STEP 4: Checkpoint conversation & project state + KV-reconstruction metadata
            def step_4():
                nonlocal checkpoint_doc
                ep_snap = self._endpoint_prober(self.config.get("endpoints", []))
                kv_recon = []
                for ep in ep_snap.get("endpoints", []):
                    if ep.get("reachable") or ep.get("loaded"):
                        kv_recon.append({
                            "endpoint_id": ep["id"],
                            "origin": ep["origin"],
                            "model": ep.get("model"),
                            "quantization": ep.get("quantization"),
                            "kv_snapshot_supported": False,
                            "reconstruction_strategy": "prefix_replay_from_checkpoint",
                            "kv_allocation": ep.get("kv_allocation"),
                            "configured_ctx": ep.get("configured_ctx"),
                            "populated_ctx": ep.get("populated_ctx"),
                            "active_slot_ids": [s["id"] for s in ep.get("slots", []) if s.get("is_processing")],
                        })
                checkpoint_doc = {
                    "tx_id": tx_id,
                    "created_at": _utc_now(),
                    "from_profile": prev_profile_id,
                    "to_profile": target_profile,
                    "previous_learning_intensity": prev_intensity,
                    "unfinished_objectives": saved_objectives,
                    "kv_reconstruction_metadata": kv_recon,
                    "project_continuity": {
                        "active_profile_before": prev_profile_id,
                        "config_source": self.config_source,
                        "kanban_dispatch_untouched": True,
                    },
                }
                cp_path = self.checkpoint_dir / "checkpoints" / f"cp_{tx_id}.json"
                cp_sha = _atomic_write_json(cp_path, checkpoint_doc)
                tx["checkpoint_path"] = str(cp_path)
                tx["checkpoint_sha256"] = cp_sha
                return {"checkpoint_file": cp_path.name, "sha256": cp_sha, "kv_entries": len(kv_recon)}
            _run_step(4, step_4)

            # STEP 5: Unload affected models cleanly (managed engine PIDs ONLY)
            def step_5():
                stopped = []
                for eng in prev_spec.get("engines", []):
                    if dry_run:
                        stopped.append({"endpoint_id": eng.get("endpoint_id"), "detail": "dry_run_skipped"})
                        continue
                    ok, msg = self._engine_stopper(eng)
                    if not ok:
                        raise RuntimeError(msg)
                    stopped.append({"endpoint_id": eng.get("endpoint_id"), "detail": msg})
                return {"unloaded_engines": stopped, "unrelated_apps_touched": 0}
            _run_step(5, step_5)

            # STEP 6: Confirm VRAM release via NVML/nvidia-smi per hardware UUID
            def step_6():
                gpu_snap = self._gpu_reader()
                live_gpus = gpu_snap.get("gpus") or []
                by_uuid = gpu_snap.get("by_uuid") or {g["uuid"]: g for g in live_gpus if g.get("uuid")}
                vram_checks = {}
                for eng in target_spec.get("engines", []):
                    uid = self._resolve_gpu_uuid(eng.get("gpu_role"), eng.get("gpu_uuid"), live_gpus)
                    if not uid:
                        continue
                    req_free_mib = float(eng.get("vram_release_target_mib", 512))
                    timeout_s = 0.2 if dry_run else float(eng.get("vram_release_timeout_s", 5.0))
                    deadline = time.monotonic() + timeout_s
                    free_mib = None
                    while True:
                        snap_now = self._gpu_reader()
                        cur = (snap_now.get("by_uuid") or {}).get(uid) or by_uuid.get(uid)
                        if cur is None:
                            break
                        free_mib = _num(cur.get("vram_free_mib"))
                        if free_mib is None and _num(cur.get("vram_free_bytes")) is not None:
                            free_mib = round(float(cur["vram_free_bytes"]) / 1048576.0, 1)
                        if free_mib is None or free_mib >= req_free_mib or time.monotonic() >= deadline:
                            break
                        time.sleep(min(0.25, max(0.02, deadline - time.monotonic())))
                    vram_checks[uid] = {"free_mib": free_mib, "required_free_mib": req_free_mib}
                    if free_mib is not None and free_mib < req_free_mib and not dry_run:
                        raise RuntimeError(
                            f"VRAM release confirmation failed on {uid}: {free_mib:.1f} MiB free < {req_free_mib:.1f} MiB required"
                        )
                return {"vram_by_uuid": vram_checks}
            _run_step(6, step_6)

            # STEP 7: Assign GPU resources deterministically by hardware UUID
            def step_7():
                nonlocal target_bindings
                gpu_snap = self._gpu_reader()
                live_gpus = gpu_snap.get("gpus") or []
                live_uuids = {g["uuid"]: g for g in live_gpus if g.get("uuid")}
                bindings = {}
                for role, assignment in (target_spec.get("gpu_assignments") or {}).items():
                    cfg_gpu = (self.config.get("gpus") or {}).get(role) or {}
                    explicit = assignment.get("gpu_uuid") or cfg_gpu.get("uuid")
                    resolved = self._resolve_gpu_uuid(role, explicit, live_gpus)
                    if explicit and live_uuids and explicit not in live_uuids:
                        raise RuntimeError(f"Required hardware UUID {explicit} for role '{role}' not present in live GPUs")
                    bindings[role] = {
                        "gpu_uuid": resolved,
                        "gpu_name": (live_uuids.get(resolved) or {}).get("name") if resolved else None,
                        "workload": assignment.get("workload"),
                        "exclusive": bool(assignment.get("exclusive", False)),
                        "env": {
                            "CUDA_DEVICE_ORDER": "PCI_BUS_ID",
                            "CUDA_VISIBLE_DEVICES": resolved or "",
                            "NVIDIA_VISIBLE_DEVICES": resolved or "",
                        },
                    }
                target_bindings = bindings
                tx["gpu_bindings"] = bindings
                return {"bindings": bindings}
            _run_step(7, step_7)

            # STEP 8: Load target profile engine configuration (config-driven)
            def step_8():
                loaded = []
                for eng in target_spec.get("engines", []):
                    role = eng.get("gpu_role") or "primary"
                    binding = target_bindings.get(role) or {}
                    uid = eng.get("gpu_uuid") or binding.get("gpu_uuid") or ""
                    gpu_env = {
                        "CUDA_DEVICE_ORDER": "PCI_BUS_ID",
                        "CUDA_VISIBLE_DEVICES": uid,
                        "NVIDIA_VISIBLE_DEVICES": uid,
                    }
                    if dry_run:
                        loaded.append({"endpoint_id": eng.get("endpoint_id"), "gpu_uuid": uid, "mode": "dry_run"})
                        continue
                    pid = self._engine_launcher(eng, gpu_env)
                    if pid is not None:
                        launched_target_engines.append(eng)
                    loaded.append({
                        "endpoint_id": eng.get("endpoint_id"),
                        "gpu_uuid": uid,
                        "launched_pid": pid,
                        "mode": "managed_launch" if pid is not None else "config_bound",
                    })
                return {"loaded_engines": loaded}
            _run_step(8, step_8)

            # STEP 9: Run health & live inference smoke check (bounded readiness polling, VM-R1)
            def step_9():
                nonlocal step9_readiness, step9_ready_endpoints
                self._readiness_state = READINESS_STARTING
                self._readiness_detail = f"Polling target engines for HTTP 200 readiness ({target_profile})"
                launched_ids = {e.get("endpoint_id") for e in launched_target_engines}
                checks = []
                ready_eps = []
                saw_starting = False
                saw_degraded = False
                use_structured = (self._smoke_checker == self._default_smoke_check)
                for eng in target_spec.get("engines", []):
                    ep_id = eng.get("endpoint_id")
                    if dry_run:
                        checks.append({"endpoint_id": ep_id, "ok": True, "readiness": "DRY_RUN", "detail": "dry_run_validated"})
                        continue
                    eng_check = dict(eng)
                    if ep_id in launched_ids:
                        eng_check["_launched_in_step8"] = True
                    if use_structured:
                        ev = self._evaluate_engine_readiness(eng_check)
                        ok = bool(ev["ok"])
                        msg = str(ev["detail"])
                        readiness_tag = str(ev["readiness"])
                    else:
                        ok, msg = self._smoke_checker(eng_check)
                        msg_l = str(msg).lower()
                        if not ok:
                            readiness_tag = READINESS_STARTING if ("503" in msg_l or "loading" in msg_l or "starting" in msg_l) else READINESS_FAILED
                        elif "passive config-bound" in msg_l or "degraded" in msg_l:
                            readiness_tag = READINESS_DEGRADED
                        elif "starting" in msg_l or "503" in msg_l:
                            readiness_tag = READINESS_STARTING
                        else:
                            readiness_tag = READINESS_READY
                    checks.append({"endpoint_id": ep_id, "ok": ok, "readiness": readiness_tag, "detail": msg})
                    if not ok:
                        step9_readiness = readiness_tag
                        raise RuntimeError(msg)
                    if readiness_tag == READINESS_READY:
                        ep_meta = self._endpoint_by_id(str(ep_id or ""))
                        ready_eps.append({
                            "endpoint_id": ep_id,
                            "origin": ep_meta["origin"] if ep_meta else None,
                            "model": eng.get("model"),
                        })
                    elif readiness_tag == READINESS_STARTING:
                        saw_starting = True
                    elif readiness_tag == READINESS_DEGRADED:
                        saw_degraded = True
                step9_ready_endpoints = ready_eps
                if saw_starting:
                    step9_readiness = READINESS_STARTING
                elif saw_degraded:
                    step9_readiness = READINESS_DEGRADED
                else:
                    step9_readiness = READINESS_READY
                return {"checks": checks, "readiness": step9_readiness, "ready_endpoint_count": len(ready_eps)}
            _run_step(9, step_9)

            # STEP 10: Restore eligible agents with honest replay_mode tagging (VM-R2)
            def step_10():
                eligible = saved_objectives.get("unfinished_tasks") or []
                active_cb = replay_callback or self._replay_callback
                replay_mode = REPLAY_MODE_RECEIPT
                replay_verified = False
                replay_detail: Any = None
                replayed_endpoints: list[str] = []

                if not dry_run and step9_ready_endpoints and active_cb is not None:
                    try:
                        cb_res = active_cb(copy.deepcopy(checkpoint_doc), copy.deepcopy(step9_ready_endpoints))
                        if cb_res is True:
                            replay_mode = REPLAY_MODE_VERIFIED
                            replay_verified = True
                            replayed_endpoints = [str(e["endpoint_id"]) for e in step9_ready_endpoints if e.get("endpoint_id")]
                            replay_detail = {"via": "replay_callback", "verified": True}
                        elif isinstance(cb_res, dict) and (cb_res.get("verified") is True or cb_res.get("ok") is True):
                            replay_mode = REPLAY_MODE_VERIFIED
                            replay_verified = True
                            replayed_endpoints = list(cb_res.get("endpoints") or [str(e["endpoint_id"]) for e in step9_ready_endpoints if e.get("endpoint_id")])
                            replay_detail = cb_res
                        else:
                            replay_detail = {"via": "replay_callback", "verified": False, "result": cb_res}
                    except Exception as cb_exc:
                        replay_detail = {"via": "replay_callback", "verified": False, "error": str(cb_exc)}
                elif not dry_run and step9_ready_endpoints and isinstance(checkpoint_replay, dict) and (
                    checkpoint_replay.get("summary") or checkpoint_replay.get("prompt")
                ):
                    want_ep_id = checkpoint_replay.get("endpoint_id")
                    chosen = next(
                        (e for e in step9_ready_endpoints if not want_ep_id or e.get("endpoint_id") == want_ep_id),
                        step9_ready_endpoints[0],
                    )
                    if chosen.get("origin"):
                        replay_text = _clean_text(checkpoint_replay.get("summary") or checkpoint_replay.get("prompt"), 2000) or "Checkpoint summary"
                        replay_path = str(checkpoint_replay.get("path") or "/v1/chat/completions")
                        model_name = str(checkpoint_replay.get("model") or chosen.get("model") or "default")
                        r_code, _, r_ms = _loopback_post_json(
                            chosen["origin"],
                            replay_path,
                            {
                                "model": model_name,
                                "messages": [
                                    {"role": "system", "content": "Acknowledge restored checkpoint summary concisely."},
                                    {"role": "user", "content": replay_text},
                                ],
                                "max_tokens": 8,
                                "temperature": 0.0,
                            },
                            timeout=8.0,
                        )
                        if r_code == 200:
                            replay_mode = REPLAY_MODE_VERIFIED
                            replay_verified = True
                            replayed_endpoints = [str(chosen["endpoint_id"])]
                            replay_detail = {"via": "loopback_endpoint_replay", "endpoint_id": chosen["endpoint_id"], "http_status": 200, "latency_ms": r_ms}
                        else:
                            replay_detail = {"via": "loopback_endpoint_replay", "endpoint_id": chosen["endpoint_id"], "http_status": r_code, "verified": False}
                else:
                    replay_detail = {
                        "reason": (
                            "dry_run_mode"
                            if dry_run
                            else "no_ready_endpoint"
                            if not step9_ready_endpoints
                            else "no_replay_callback_or_summary_supplied"
                        )
                    }

                restore_receipt = {
                    "tx_id": tx_id,
                    "restored_at": _utc_now(),
                    "target_profile": target_profile,
                    "eligible_agent_count": len(eligible),
                    "kv_reconstruction_checkpoint": tx["checkpoint_path"],
                    "replay_mode": replay_mode,
                    "replay_verified": replay_verified,
                    "replayed_endpoints": replayed_endpoints,
                    "replay_detail": replay_detail,
                    "kanban_mutated": False,
                }
                tx["replay_mode"] = replay_mode
                _atomic_write_json(self.checkpoint_dir / f"restore_{tx_id}.json", restore_receipt)
                return restore_receipt
            _run_step(10, step_10)

            # STEP 11: Resume scheduling, clear global intake sentinel & update Verdant Mind learning intensity
            def step_11():
                target_intensity = str(target_spec.get("learning_intensity") or "creative").lower()
                if target_intensity not in VALID_LEARNING_INTENSITIES:
                    target_intensity = "creative"
                if not dry_run:
                    self.previous_profile = prev_profile_id
                    self.active_profile = target_profile
                    self.learning_intensity = target_intensity
                self._intake_paused = False
                _atomic_write_json(self._intake_flag_file(), {
                    "paused": False,
                    "tx_id": tx_id,
                    "resumed_at": _utc_now(),
                    "active_profile": self.active_profile,
                })
                self._clear_global_intake_sentinel()
                self._persist_active_state()
                return {
                    "intake_paused": False,
                    "global_sentinel_cleared": True,
                    "active_profile": self.active_profile,
                    "learning_intensity": self.learning_intensity,
                }
            _run_step(11, step_11)

            # STEP 12: Finalize commit (truthful readiness status — never collapse STARTING/DEGRADED to READY)
            def step_12():
                final_readiness = READINESS_READY if dry_run else step9_readiness
                self._readiness_state = final_readiness
                if final_readiness == READINESS_READY:
                    self._readiness_detail = f"Active profile {self.active_profile} verified ready"
                elif final_readiness == READINESS_STARTING:
                    self._readiness_detail = f"Active profile {self.active_profile} has optional engine(s) still starting (HTTP 503)"
                else:
                    self._readiness_detail = f"Active profile {self.active_profile} committed in degraded readiness"
                tx["readiness_status"] = final_readiness
                if dry_run:
                    tx["status"] = "DRY_RUN_COMMITTED"
                elif final_readiness == READINESS_READY:
                    tx["status"] = "COMMITTED"
                else:
                    tx["status"] = "COMMITTED_DEGRADED"
                tx["finished_at"] = _utc_now()
                return {
                    "action": "committed",
                    "rollback_triggered": False,
                    "readiness_status": final_readiness,
                    "replay_mode": tx.get("replay_mode", REPLAY_MODE_RECEIPT),
                }
            _run_step(12, step_12)

            return copy.deepcopy(tx)

        except Exception as failure:
            # STEP 12 AUTOMATIC ROLLBACK TO PREVIOUS PROFILE
            tx["error"] = str(failure)
            tx["rollback_triggered"] = True
            rb_rec = tx["steps"][11]
            rb_rec["status"] = "running"
            rb_rec["started_at"] = _utc_now()
            rb_t0 = time.monotonic()
            rollback_actions: list[dict[str, Any]] = []
            rb_ok = True
            try:
                # Unload any target engines that were started
                for eng in launched_target_engines:
                    ok, msg = self._engine_stopper(eng)
                    rollback_actions.append({"action": "unload_failed_target", "endpoint_id": eng.get("endpoint_id"), "ok": ok, "detail": msg})
                # Restore previous profile config & bindings
                gpu_snap = self._gpu_reader()
                live_gpus = gpu_snap.get("gpus") or []
                for eng in prev_spec.get("engines", []):
                    uid = self._resolve_gpu_uuid(eng.get("gpu_role"), eng.get("gpu_uuid"), live_gpus) or ""
                    gpu_env = {
                        "CUDA_DEVICE_ORDER": "PCI_BUS_ID",
                        "CUDA_VISIBLE_DEVICES": uid,
                        "NVIDIA_VISIBLE_DEVICES": uid,
                    }
                    pid = self._engine_launcher(eng, gpu_env) if not dry_run else None
                    eng_rb = dict(eng)
                    if pid is not None:
                        eng_rb["_launched_in_step8"] = True
                    ok, msg = self._smoke_checker(eng_rb) if not dry_run else (True, "dry_run_rollback")
                    rollback_actions.append({
                        "action": "restore_previous_engine",
                        "endpoint_id": eng.get("endpoint_id"),
                        "gpu_uuid": uid,
                        "pid": pid,
                        "health_ok": ok,
                        "detail": msg,
                    })
                    if not ok:
                        rb_ok = False
                self.active_profile = prev_profile_id
                self.learning_intensity = prev_intensity
                self._intake_paused = False
                _atomic_write_json(self._intake_flag_file(), {
                    "paused": False,
                    "tx_id": tx_id,
                    "rolled_back_at": _utc_now(),
                    "active_profile": prev_profile_id,
                })
                self._clear_global_intake_sentinel()
                self._persist_active_state()
            except Exception as rb_exc:
                rb_ok = False
                rollback_actions.append({"action": "rollback_exception", "detail": str(rb_exc)})
                self._intake_paused = False
                self._clear_global_intake_sentinel()

            rb_rec["status"] = "rolled_back" if rb_ok else "failed"
            rb_rec["finished_at"] = _utc_now()
            rb_rec["duration_ms"] = round((time.monotonic() - rb_t0) * 1000.0, 2)
            rb_rec["detail"] = {
                "action": "automatic_rollback",
                "restored_profile": prev_profile_id,
                "restored_learning_intensity": prev_intensity,
                "rollback_verified": rb_ok,
                "global_sentinel_cleared": True,
                "steps": rollback_actions,
            }
            tx["rollback_status"] = "ROLLED_BACK" if rb_ok else "ROLLBACK_DEGRADED"
            tx["readiness_status"] = READINESS_READY if rb_ok else READINESS_FAILED
            tx["status"] = tx["rollback_status"]
            tx["finished_at"] = _utc_now()
            self._readiness_state = READINESS_READY if rb_ok else READINESS_FAILED
            self._readiness_detail = (
                f"Rolled back cleanly to {prev_profile_id}"
                if rb_ok
                else f"Rollback to {prev_profile_id} failed readiness verification"
            )
            self._record_journal(tx)
            return copy.deepcopy(tx)
        finally:
            self._switch_in_progress = False
            self._active_tx = tx
            self._tx_lock.release()

    def rollback_to_previous(self, *, acknowledge_switch: bool = False, dry_run: bool = False) -> dict[str, Any]:
        if not self.previous_profile:
            raise ValueError("No previous profile recorded to roll back to")
        return self.switch_profile(
            self.previous_profile,
            acknowledge_switch=acknowledge_switch,
            dry_run=dry_run,
            reason="manual_rollback",
            allow_when_paused=True,
        )

    def _enrich_gpus_with_endpoints(self, gpus: list[dict[str, Any]], endpoints_deck: dict[str, Any]) -> list[dict[str, Any]]:
        """Attach model residency, expert distribution, and KV allocation onto matching GPU UUIDs."""
        enriched = [copy.deepcopy(g) for g in gpus]
        by_uuid = {g["uuid"]: g for g in enriched if g.get("uuid")}
        for ep in endpoints_deck.get("endpoints") or []:
            if not (ep.get("reachable") and ep.get("loaded")):
                continue
            uid = ep.get("gpu_uuid")
            if not uid:
                uid = self._resolve_gpu_uuid(ep.get("gpu_role"), None, enriched)
            target_gpu = by_uuid.get(uid) if uid else (enriched[0] if enriched else None)
            if target_gpu is None:
                continue
            residency = target_gpu.setdefault("model_residency", [])
            residency.append({
                "endpoint_id": ep["id"],
                "service": ep.get("service") or ep.get("kind"),
                "model": ep.get("model"),
                "quantization": ep.get("quantization"),
                "active_lanes": ep.get("active_lanes", 0),
                "slots_total": ep.get("slots_total", 0),
            })
            if isinstance(ep.get("expert_distribution"), dict) and ep["expert_distribution"].get("status") == "available":
                target_gpu["expert_distribution"] = copy.deepcopy(ep["expert_distribution"])
            if isinstance(ep.get("kv_allocation"), dict) and ep["kv_allocation"].get("status") == "available":
                target_gpu["kv_allocation"] = copy.deepcopy(ep["kv_allocation"])
        return enriched

    def _get_endpoints_cached(self, ttl: float = 2.0) -> dict[str, Any]:
        now = time.monotonic()
        with self._cache_lock:
            if self._cached_endpoints is not None and (now - self._cached_endpoints_at) < ttl:
                return copy.deepcopy(self._cached_endpoints)
        fresh = self._endpoint_prober(self.config.get("endpoints") or [])
        with self._cache_lock:
            self._cached_endpoints = fresh
            self._cached_endpoints_at = now
        return copy.deepcopy(fresh)

    def _get_agents_cached(self, system_processes: list[dict[str, Any]] | None, ttl: float = 4.0) -> dict[str, Any]:
        now = time.monotonic()
        with self._cache_lock:
            if self._cached_agents is not None and (now - self._cached_agents_at) < ttl:
                return copy.deepcopy(self._cached_agents)
        fresh = read_agents_deck(self.config.get("kanban_db_path"), self.config.get("a2a_dir"), system_processes)
        with self._cache_lock:
            self._cached_agents = fresh
            self._cached_agents_at = now
        return copy.deepcopy(fresh)

    def ai_activity_compat(self) -> dict[str, Any]:
        """Produce a Work & Agents compatible summary from multi-endpoint telemetry."""
        deck = self._get_endpoints_cached(ttl=1.8)
        primary = next((e for e in deck["endpoints"] if e.get("reachable") and e.get("loaded")), None)
        if primary is None:
            return {"available": False, "endpoints": deck["endpoints"]}
        return {
            "available": True,
            "sampled_at_ms": primary["sampled_at_ms"],
            "loading": primary["loading"],
            "loaded": primary["loaded"],
            "model": primary["model"] or "",
            "quantization": primary["quantization"],
            "service": primary.get("service") or primary.get("kind") or "",
            "slots_total": deck["slots_total"],
            "active_slots": deck["active_lanes_total"],
            "slots_queued": deck["slots_queued_total"],
            "aggregate_decode_tok_s": deck["aggregate_decode_tok_s"],
            "aggregate_prefill_tok_s": deck["aggregate_prefill_tok_s"],
            "preemptions": deck["preemptions_total"],
            "requests_total": primary["requests_total"],
            "context_native": primary["configured_ctx"],
            "total_ctx_used": primary["populated_ctx"],
            "prefilling_slots": primary["prefilling_slots"],
            "decoding_slots": primary["decoding_slots"],
            "slots": primary["slots"],
            "endpoints": deck["endpoints"],
        }

    def profiles_snapshot(self) -> dict[str, Any]:
        gpu_snap = self._gpu_reader()
        live_gpus = gpu_snap.get("gpus") or []
        ordered = []
        for pid in ("max_ai_swarm", "max_intelligence", "creative_studio", "game_development"):
            spec = self.config["profiles"].get(pid)
            if not spec:
                continue
            bindings = {}
            for role, assign in (spec.get("gpu_assignments") or {}).items():
                uid = self._resolve_gpu_uuid(role, assign.get("gpu_uuid"), live_gpus)
                bindings[role] = {
                    "gpu_uuid": uid,
                    "workload": assign.get("workload"),
                    "exclusive": bool(assign.get("exclusive", False)),
                }
            ordered.append({
                "id": pid,
                "name": spec.get("name", pid),
                "short_label": spec.get("short_label", pid),
                "description": spec.get("description", ""),
                "learning_intensity": spec.get("learning_intensity", "creative"),
                "default": bool(spec.get("default", False)),
                "active": pid == self.active_profile,
                "gpu_bindings": bindings,
                "engine_count": len(spec.get("engines") or []),
            })
        return {
            "schema": SCHEMA_PROFILES,
            "config_source": self.config_source,
            "active_profile": self.active_profile,
            "previous_profile": self.previous_profile,
            "learning_intensity": self.learning_intensity,
            "intake_paused": self._intake_paused,
            "readiness": self.readiness_status(),
            "profiles": ordered,
        }

    def journal_snapshot(self) -> dict[str, Any]:
        doc = self._read_journal_doc()
        return {
            "schema": SCHEMA_JOURNAL,
            "checkpoint_dir": str(self.checkpoint_dir),
            "active_transaction": copy.deepcopy(self._active_tx),
            "transactions": list(reversed(doc.get("transactions", [])[-20:])),
        }

    def vision_snapshot(self) -> dict[str, Any]:
        return self._get_vision_cached(ttl=2.0)

    def anomalies_snapshot(self) -> dict[str, Any]:
        gpu_snap = self._gpu_reader()
        endpoints_deck = self._get_endpoints_cached(ttl=2.0)
        obs = self.observer.snapshot() if self.observer is not None else {}
        anc_snap = self.ancilla.snapshot(include_token=False) if self.ancilla is not None else None
        event_health = self._get_event_health_cached(ttl=120.0)
        hw_health = evaluate_hardware_health(gpu_snap, event_health)
        return self._anomaly_monitor.evaluate(
            gpus=gpu_snap.get("gpus") or [],
            hardware=obs.get("hardware"),
            endpoints_deck=endpoints_deck,
            ancilla_snapshot=anc_snap,
            hooks_dir=self.config.get("hooks_dir"),
            hardware_health=hw_health,
            gpu_inventory_error=gpu_snap.get("error") if isinstance(gpu_snap, dict) else "missing_gpu_snapshot",
        )

    def snapshot(self, include_token: bool = False) -> dict[str, Any]:
        gpu_snap = self._gpu_reader()
        endpoints_deck = self._get_endpoints_cached(ttl=2.0)
        raw_compute = [g for g in (gpu_snap.get("gpus") or []) if not g.get("inventory_only")]
        raw_others = list(gpu_snap.get("other_devices") or [g for g in (gpu_snap.get("gpus") or []) if g.get("inventory_only")])
        enriched_gpus = self._enrich_gpus_with_endpoints(raw_compute, endpoints_deck)
        obs = self.observer.snapshot() if self.observer is not None else {}
        sys_procs = (obs.get("system") or {}).get("processes") if isinstance(obs.get("system"), dict) else None
        agents_deck = self._get_agents_cached(sys_procs, ttl=4.0)
        verdant_deck = read_verdant_mind_deck(
            self.config.get("verdant_metrics_path"),
            fallback_intensity=self.learning_intensity,
            fallback_profile=self.active_profile,
        )
        vision_deck = self._get_vision_cached(ttl=2.0)
        event_health = self._get_event_health_cached(ttl=120.0)
        hw_health = evaluate_hardware_health(gpu_snap, event_health)
        anc_snap = self.ancilla.snapshot(include_token=False) if self.ancilla is not None else None
        anomalies = self._anomaly_monitor.evaluate(
            gpus=enriched_gpus,
            hardware=obs.get("hardware"),
            endpoints_deck=endpoints_deck,
            ancilla_snapshot=anc_snap,
            hooks_dir=self.config.get("hooks_dir"),
            hardware_health=hw_health,
            gpu_inventory_error=gpu_snap.get("error") if isinstance(gpu_snap, dict) else "missing_gpu_snapshot",
        )
        journal_doc = self._read_journal_doc()
        recent_tx = self._active_tx or (journal_doc["transactions"][-1] if journal_doc["transactions"] else None)
        readiness = self.readiness_status(endpoints_deck)
        payload: dict[str, Any] = {
            "schema": SCHEMA_SNAPSHOT,
            "sampled_at": _utc_now(),
            "config_source": self.config_source,
            "active_profile": self.active_profile,
            "previous_profile": self.previous_profile,
            "learning_intensity": self.learning_intensity,
            "intake_paused": readiness["intake_paused"],
            "readiness": readiness,
            "profiles": self.profiles_snapshot()["profiles"],
            "transaction": copy.deepcopy(recent_tx),
            "gpus": {
                "available": bool(enriched_gpus),
                "device_count": len(enriched_gpus),
                "other_count": len(raw_others),
                "total_detected_count": len(enriched_gpus) + len(raw_others),
                "devices": enriched_gpus,
                "other_devices": copy.deepcopy(raw_others),
                "all_devices": enriched_gpus + copy.deepcopy(raw_others),
                "by_uuid": {g["uuid"]: g for g in enriched_gpus if g.get("uuid")},
            },
            "inference": endpoints_deck,
            "agents": agents_deck,
            "verdant_vision": vision_deck,
            "verdant_mind": verdant_deck,
            "hardware_health": hw_health,
            "anomalies": anomalies,
        }
        if include_token:
            payload["request_token"] = self.token
        return payload
