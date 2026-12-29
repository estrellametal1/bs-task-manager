"""BS Task Manager Hermes plugin — loopback-only dashboard queries and launch.

Registers four tools through the public plugin API (``ctx.register_tool``):

* ``bs_task_manager_status``  — identity, build, phase and PID of a running
  local BS Task Manager instance (``/api/health``).
* ``bs_task_manager_metrics`` — hardware/system/GPU snapshot plus local AI
  activity (``/api/status`` + ``/api/ai/activity``).
* ``bs_task_manager_ancilla`` — Ancilla AI health (``/api/ancilla/status``);
  reports the graceful "engine not bundled" state instead of failing.
* ``bs_task_manager_launch``  — opens the local dashboard in the default
  browser after confirming an instance is reachable.

Security and behaviour disclosure (also in README.md):

* Every HTTP request is loopback-only. ``127.0.0.1``, ``localhost`` and ``::1``
  are accepted; every other host is rejected in code before any socket opens.
* System proxies are disabled and redirects are refused, so a request can never
  leave the machine after the address check.
* Reads only. The plugin never POSTs, never writes files, never touches
  hardware control endpoints.
* No shell commands, no subprocesses, no credentials, no environment reads,
  no telemetry, no external network calls of any kind.
* ``bs_task_manager_launch`` uses the stdlib ``webbrowser`` module, which
  starts the user's default browser application. That is the only process the
  plugin can cause, and only on explicit tool invocation.
* Standard library only. No third-party dependencies.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

DEFAULT_BASE_URL = "http://127.0.0.1:8768"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
TIMEOUT_SECONDS = 6.0
USER_AGENT = "hermes-bs-task-manager-plugin/1.0.0"

_STATUS_SCHEMA = {
    "name": "bs_task_manager_status",
    "description": (
        "Query a local BS Task Manager (BrainSlayer OS) dashboard for instance "
        "identity and health: application id, version, build, phase, PID, port "
        "and start time. Loopback-only HTTP read; no instance side effects."
    ),
    "parameters": {"type": "object", "properties": {}, "required": []},
}

_METRICS_SCHEMA = {
    "name": "bs_task_manager_metrics",
    "description": (
        "Read a live snapshot from a local BS Task Manager dashboard: CPU and "
        "memory pressure, GPU availability and key telemetry, and local AI "
        "activity (slots, decode rate). Loopback-only HTTP read."
    ),
    "parameters": {"type": "object", "properties": {}, "required": []},
}

_ANCILLA_SCHEMA = {
    "name": "bs_task_manager_ancilla",
    "description": (
        "Report Ancilla AI health from a local BS Task Manager dashboard: "
        "availability, engine name and load state, VRAM, mode/stance, "
        "normal/restore/bench flags, GPU controller state, frozen-app and "
        "checked-window counts, and reason when unavailable or degraded. "
        "Loopback-only HTTP read; returns only documented status fields and "
        "never exposes request tokens."
    ),
    "parameters": {"type": "object", "properties": {}, "required": []},
}

_LAUNCH_SCHEMA = {
    "name": "bs_task_manager_launch",
    "description": (
        "Confirm a local BS Task Manager instance is reachable, then open its "
        "dashboard in the default browser. Starts the browser application on "
        "explicit invocation; makes no other change."
    ),
    "parameters": {"type": "object", "properties": {}, "required": []},
}


class _BlockRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)

    def http_error_301(self, req, fp, code, msg, headers):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)
    http_error_302 = http_error_301
    http_error_303 = http_error_301
    http_error_307 = http_error_301
    http_error_308 = http_error_301


# No system proxies and no redirect following: a loopback request must stay on
# this machine even if the environment configures a proxy or the server redirects.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _BlockRedirect())


def _loopback_base(base_url: str) -> str:
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("base_url must be an http(s) URL")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("base_url must not include userinfo")
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise ValueError(
            f"refusing non-loopback host {host!r}: this plugin only talks to a "
            "local BS Task Manager instance"
        )
    if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment or "?" in base_url or "#" in base_url:
        raise ValueError("base_url must not include a path, query, or fragment")
    _ = parsed.port
    return f"{parsed.scheme}://{parsed.netloc}"


def _get(base_url: str, path: str):
    """GET one loopback path. Returns (status_code, parsed_body_or_error_text)."""
    url = _loopback_base(base_url) + path
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
    )
    try:
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read(4 * 1024 * 1024)
            code = response.status
    except urllib.error.HTTPError as exc:
        body = exc.read(1024 * 1024)
        code = exc.code
    except (urllib.error.URLError, OSError) as exc:
        return 0, f"unreachable: {getattr(exc, 'reason', exc)}"
    try:
        return code, json.loads(body.decode("utf-8", "replace"))
    except Exception:
        return code, body[:400].decode("utf-8", "replace")


def _base_of(ctx) -> str:
    try:
        value = ctx.get_config("base_url", DEFAULT_BASE_URL)
    except Exception:
        value = DEFAULT_BASE_URL
    return value if isinstance(value, str) and value.strip() else DEFAULT_BASE_URL


def _status(ctx, **kwargs) -> str:
    base = _base_of(ctx)
    code, data = _get(base, "/api/health")
    if code != 200 or not isinstance(data, dict):
        return json.dumps({
            "reachable": False, "http_status": code, "base_url": base,
            "detail": data if isinstance(data, str) else "no health payload",
        })
    return json.dumps({
        "reachable": True,
        "base_url": base,
        "application_id": data.get("application_id"),
        "version": data.get("version"),
        "build_id": data.get("build_id"),
        "phase": data.get("phase"),
        "portable": data.get("portable"),
        "pid": data.get("pid"),
        "started_at": data.get("started_at"),
        "data_dir_present": bool(data.get("data_dir")),
    })


def _metrics(ctx, **kwargs) -> str:
    base = _base_of(ctx)
    code, data = _get(base, "/api/status")
    if code != 200 or not isinstance(data, dict):
        return json.dumps({
            "reachable": False, "http_status": code, "base_url": base,
            "detail": data if isinstance(data, str) else "no status payload",
        })
    hardware = data.get("hardware") or {}
    system = data.get("system") or {}
    gpu = (data.get("hardware") or {}).get("gpu") or {}
    snapshot = {
        "reachable": True,
        "sampled_at": data.get("sampled_at"),
        "cpu_active_percent": hardware.get("cpu_active_percent"),
        "ram_used_bytes": hardware.get("ram_used_bytes"),
        "ram_total_bytes": hardware.get("ram_total_bytes"),
        "system_status": system.get("status"),
        "gpu_available": gpu.get("available"),
        "gpu_name": gpu.get("name"),
        "gpu_temperature_c": gpu.get("temperature_c"),
        "gpu_utilization_percent": gpu.get("utilization_percent"),
    }
    act_code, activity = _get(base, "/api/ai/activity")
    if act_code == 200 and isinstance(activity, dict):
        snapshot["ai_activity_available"] = activity.get("available")
        snapshot["ai_active_slots"] = activity.get("active_slots")
        snapshot["ai_decode_tok_s"] = activity.get("aggregate_decode_tok_s")
    else:
        snapshot["ai_activity_available"] = False
    return json.dumps(snapshot)


def _scalar(value):
    return value if isinstance(value, (str, int, float, bool)) else None


def _ancilla(ctx, **kwargs) -> str:
    base = _base_of(ctx)
    code, data = _get(base, "/api/ancilla/status")
    if code != 200 or not isinstance(data, dict):
        reason = None
        if isinstance(data, dict):
            reason = next(
                (v for v in (data.get("error"), data.get("detail"), data.get("reason"))
                 if isinstance(v, str) and v),
                None,
            )
        elif isinstance(data, str) and data:
            reason = data
        return json.dumps({
            "reachable": False,
            "available": False,
            "http_status": code,
            "reason": reason or "Ancilla status unavailable on this instance",
        })
    base_state = data.get("base_state") if isinstance(data.get("base_state"), dict) else {}
    available = bool(data.get("available")) if "available" in data else True
    mode = _scalar(data.get("mode"))
    stance = _scalar(base_state.get("stance"))
    if mode is None:
        mode = stance
    reason = next(
        (v for v in (data.get("reason"), data.get("detail"), data.get("error"))
         if isinstance(v, str) and v),
        None,
    )
    if not available and reason is None:
        reason = "Ancilla engine not bundled or unavailable on this instance"
    # Return only the documented scalar status fields; never forward the raw
    # /api/ancilla/status payload (which includes the local CSRF request_token).
    return json.dumps({
        "reachable": True,
        "available": available,
        "engine_name": _scalar(data.get("engine_name")),
        "engine_loaded": _scalar(data.get("engine_loaded")),
        "vram_mib": _scalar(data.get("vram_mib")),
        "mode": mode,
        "stance": stance,
        "normal_mode": _scalar(base_state.get("normal_mode")),
        "restore_pending": _scalar(base_state.get("restore_pending")),
        "bench_paused": _scalar(base_state.get("bench_paused")),
        "gpu_controller_state": _scalar(base_state.get("gpu_controller_state")),
        "frozen_count": _scalar(data.get("frozen_count")),
        "windows_checked": _scalar(data.get("windows_checked")),
        "reason": reason,
    })


def _launch(ctx, **kwargs) -> str:
    base = _base_of(ctx)
    code, _data = _get(base, "/api/health")
    if code != 200:
        return json.dumps({
            "opened": False, "base_url": base,
            "detail": "no reachable BS Task Manager instance; start BS Task Manager first",
        })
    webbrowser.open(base + "/")
    return json.dumps({"opened": True, "base_url": base,
                       "detail": "dashboard opened in the default browser"})


def register(ctx) -> None:
    # Hermes invokes tool handlers as handler(args, **kwargs); the plugin context
    # is bound here so config (base_url) reaches the handlers correctly.
    ctx.register_tool(name="bs_task_manager_status", toolset="bs_task_manager",
                      schema=_STATUS_SCHEMA, handler=lambda args, **kw: _status(ctx),
                      description=_STATUS_SCHEMA["description"])
    ctx.register_tool(name="bs_task_manager_metrics", toolset="bs_task_manager",
                      schema=_METRICS_SCHEMA, handler=lambda args, **kw: _metrics(ctx),
                      description=_METRICS_SCHEMA["description"])
    ctx.register_tool(name="bs_task_manager_ancilla", toolset="bs_task_manager",
                      schema=_ANCILLA_SCHEMA, handler=lambda args, **kw: _ancilla(ctx),
                      description=_ANCILLA_SCHEMA["description"])
    ctx.register_tool(name="bs_task_manager_launch", toolset="bs_task_manager",
                      schema=_LAUNCH_SCHEMA, handler=lambda args, **kw: _launch(ctx),
                      description=_LAUNCH_SCHEMA["description"])