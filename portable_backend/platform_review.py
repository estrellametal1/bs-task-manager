"""Local firmware and DIMM comparison plus fail-closed Windows Event Log health gate.

No firmware or power-plan setters. All hardware event log queries fail closed:
nonzero rc, timeout, parse error, or unreadable provider NEVER reports 0 faults / healthy.
"""
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time

import psutil
from gpu_broker import atomic

HARDWARE_EVENT_PROVIDERS = (
    "Microsoft-Windows-WHEA-Logger",
    "nvlddmkm",
    "Display",
    "Microsoft-Windows-Kernel-Power",
)
HARDWARE_EVENT_IDS_CHECKED = {
    "Microsoft-Windows-WHEA-Logger": "all",
    "nvlddmkm": "all",
    "Display": [4101],
    "Microsoft-Windows-Kernel-Power": [41],
}
POST_BOOT_GRACE_SECONDS = 120
_SAFE_PROVIDER_RE = re.compile(r"^[A-Za-z0-9_.\- ]+$")


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _parse_utc_datetime(raw: str | dt.datetime) -> dt.datetime:
    """Parse an ISO-8601 timestamp or datetime and normalize strictly to UTC."""
    if isinstance(raw, dt.datetime):
        parsed = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ValueError("Empty UTC timestamp")
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        parsed = dt.datetime.fromisoformat(text)
    else:
        raise TypeError(f"Unsupported timestamp type: {type(raw).__name__}")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _format_xpath_utc(value: str | dt.datetime) -> str:
    """Format a timestamp as exact UTC ISO-8601 milliseconds ('YYYY-MM-DDTHH:MM:SS.fffZ').

    Windows Event Log XPath TimeCreated[@SystemTime>='...Z'] evaluates this literal
    directly in UTC, avoiding Windows PowerShell 5.1's Get-WinEvent -FilterHashtable
    StartTime UTC double-offset bug in UTC-negative timezones.
    """
    utc_dt = _parse_utc_datetime(value)
    return f"{utc_dt.strftime('%Y-%m-%dT%H:%M:%S')}.{utc_dt.microsecond // 1000:03d}Z"


def build_event_xpath(
    provider: str,
    start_utc: str | dt.datetime,
    event_id: int | None = None,
) -> str:
    """Build an explicit UTC ISO-8601 Windows Event Log XPath query (timezone-invariant)."""
    prov = str(provider or "").strip()
    if not prov or not _SAFE_PROVIDER_RE.match(prov):
        raise ValueError(f"Unsafe Event Log provider name: {provider!r}")
    start_str = _format_xpath_utc(start_utc)
    id_clause = f" and (EventID={int(event_id)})" if event_id is not None else ""
    return (
        f"*[System[Provider[@Name='{prov}']{id_clause} "
        f"and TimeCreated[@SystemTime>='{start_str}']]]"
    )


def _fail_closed_event_payload(
    *,
    window_start_utc: str,
    status: str = "unavailable",
    error: str = "Event log query unavailable",
    rc: int | None = None,
    counts: dict | None = None,
    since_boot: bool = False,
    post_boot_cutoff_utc: str | None = None,
) -> dict:
    c = counts or {}
    whea = c.get("whea")
    nvlddmkm = c.get("nvlddmkm")
    display_4101 = c.get("display_4101")
    kp41 = c.get("kernel_power_41")
    return {
        "status": status,
        "healthy": False,
        "fail_closed": True,
        "query_mode": "xpath_utc",
        "window_start_utc": window_start_utc,
        "checked_at_utc": _utc_now_iso(),
        "providers_checked": list(HARDWARE_EVENT_PROVIDERS),
        "event_ids_checked": {
            k: (list(v) if isinstance(v, list) else v)
            for k, v in HARDWARE_EVENT_IDS_CHECKED.items()
        },
        "whea": whea,
        "nvlddmkm": nvlddmkm,
        "display_4101": display_4101,
        "kernel_power_41": kp41,
        "unexpected_restart": kp41,
        "total_faults": None,
        "post_boot_grace_seconds": POST_BOOT_GRACE_SECONDS if since_boot else None,
        "post_boot_cutoff_utc": post_boot_cutoff_utc,
        "boot_window_faults": None,
        "post_boot_runtime_faults": None,
        "post_boot_breakdown": None,
        "rc": rc,
        "error": error,
    }


def processor_revision():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            raw = winreg.QueryValueEx(key, "Update Revision")[0]
            if isinstance(raw, bytes):
                return raw.hex()
    except (OSError, ImportError):
        pass
    return None


def query_hardware_event_health(
    *,
    window_days: int = 7,
    since_boot: bool = False,
    window_start_utc: str | None = None,
    timeout_s: float = 12.0,
) -> dict:
    """Fail-closed Windows System Event Log health query (VM-R4).

    Checks WHEA-Logger, nvlddmkm, Display (4101), and Kernel-Power (41) using
    explicit UTC ISO-8601 -FilterXPath (TimeCreated[@SystemTime>='...Z']) so
    Windows PowerShell 5.1 NEVER double-offsets local timezone in UTC-negative zones.

    Nonzero rc, timeout, parse error, or unreadable provider ALWAYS fails closed
    (status='unavailable' or 'degraded', NEVER 0 faults / healthy) and always
    exposes window_start_utc, providers_checked, and event_ids_checked.
    """
    if window_start_utc:
        try:
            start_dt = _parse_utc_datetime(str(window_start_utc))
        except (ValueError, TypeError):
            return _fail_closed_event_payload(
                window_start_utc=str(window_start_utc),
                status="unavailable",
                error="Invalid window_start_utc timestamp",
                since_boot=since_boot,
            )
    elif since_boot:
        try:
            start_dt = dt.datetime.fromtimestamp(psutil.boot_time(), tz=dt.timezone.utc)
        except Exception:
            start_dt = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    else:
        start_dt = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=max(1, int(window_days)))

    start_iso = _format_xpath_utc(start_dt)
    post_boot_cutoff_iso = (
        _format_xpath_utc(start_dt + dt.timedelta(seconds=POST_BOOT_GRACE_SECONDS))
        if since_boot
        else None
    )

    sys_root = os.environ.get("SystemRoot")
    if not sys_root:
        return _fail_closed_event_payload(
            window_start_utc=start_iso,
            status="unavailable",
            error="SystemRoot environment variable is unavailable",
            since_boot=since_boot,
            post_boot_cutoff_utc=post_boot_cutoff_iso,
        )
    ps = Path(sys_root) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # Build explicit UTC ISO-8601 XPath expressions (zero PowerShell 5.1 FilterHashtable timezone shift).
    # Fetch counts only. Never persist message bodies, machine names or event XML.
    xpath_whea = build_event_xpath("Microsoft-Windows-WHEA-Logger", start_dt, None)
    xpath_nvlddmkm = build_event_xpath("nvlddmkm", start_dt, None)
    xpath_display = build_event_xpath("Display", start_dt, 4101)
    xpath_kp41 = build_event_xpath("Microsoft-Windows-Kernel-Power", start_dt, 41)
    post_cutoff_ps = post_boot_cutoff_iso or ""
    script = (
        "$ErrorActionPreference='Stop'\n"
        f"$postBootUtc='{post_cutoff_ps}'\n"
        "$postBootDt=$null\n"
        "if($postBootUtc){$postBootDt=[DateTimeOffset]::Parse($postBootUtc,[System.Globalization.CultureInfo]::InvariantCulture).UtcDateTime}\n"
        "function CountEvents([string]$xpath) {\n"
        "    try {\n"
        "        $evts=@(Get-WinEvent -LogName 'System' -FilterXPath $xpath -MaxEvents 1000 -ErrorAction Stop)\n"
        "        $cnt=$evts.Count\n"
        "        $postCnt=$null\n"
        "        if($null -ne $postBootDt){\n"
        "            $postCnt=@($evts | Where-Object { $null -ne $_.TimeCreated -and $_.TimeCreated.ToUniversalTime() -ge $postBootDt }).Count\n"
        "        }\n"
        "        return @{ok=$true;count=$cnt;post_boot_count=$postCnt;err=$null}\n"
        "    } catch {\n"
        "        if($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*'){\n"
        "            $postCnt=if($null -ne $postBootDt){0}else{$null}\n"
        "            return @{ok=$true;count=0;post_boot_count=$postCnt;err=$null}\n"
        "        }\n"
        "        return @{ok=$false;count=$null;post_boot_count=$null;err=$_.FullyQualifiedErrorId}\n"
        "    }\n"
        "}\n"
        "@{\n"
        f"    whea=CountEvents \"{xpath_whea}\"\n"
        f"    nvlddmkm=CountEvents \"{xpath_nvlddmkm}\"\n"
        f"    display_4101=CountEvents \"{xpath_display}\"\n"
        f"    kernel_power_41=CountEvents \"{xpath_kp41}\"\n"
        "} | ConvertTo-Json -Compress -Depth 4\n"
    )
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [str(ps), "-NonInteractive", "-NoProfile", "-Command", script],
            capture_output=True,
            check=False,
            timeout=timeout_s,
            creationflags=flags,
        )
    except subprocess.TimeoutExpired:
        return _fail_closed_event_payload(
            window_start_utc=start_iso,
            status="unavailable",
            error=f"Event log query timed out after {timeout_s:.1f}s",
            since_boot=since_boot,
            post_boot_cutoff_utc=post_boot_cutoff_iso,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return _fail_closed_event_payload(
            window_start_utc=start_iso,
            status="unavailable",
            error=f"Event log query subprocess error: {type(exc).__name__}",
            since_boot=since_boot,
            post_boot_cutoff_utc=post_boot_cutoff_iso,
        )

    rc = int(getattr(proc, "returncode", -1))
    if rc != 0:
        return _fail_closed_event_payload(
            window_start_utc=start_iso,
            status="unavailable",
            error=f"Event log query returned nonzero exit code {rc}",
            rc=rc,
            since_boot=since_boot,
            post_boot_cutoff_utc=post_boot_cutoff_iso,
        )

    try:
        raw_out = proc.stdout.decode("utf-8-sig", "replace") if isinstance(proc.stdout, (bytes, bytearray)) else str(proc.stdout)
        parsed = json.loads(raw_out)
    except (ValueError, TypeError, AttributeError):
        return _fail_closed_event_payload(
            window_start_utc=start_iso,
            status="unavailable",
            error="Event log query output failed JSON parsing",
            rc=rc,
            since_boot=since_boot,
            post_boot_cutoff_utc=post_boot_cutoff_iso,
        )

    if not isinstance(parsed, dict):
        return _fail_closed_event_payload(
            window_start_utc=start_iso,
            status="unavailable",
            error="Event log query output must be a JSON object",
            rc=rc,
            since_boot=since_boot,
            post_boot_cutoff_utc=post_boot_cutoff_iso,
        )

    def _extract(key: str) -> tuple[bool, int | None, int | None, str | None]:
        val = parsed.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            post_v = 0 if (since_boot and val == 0) else None
            return True, val, post_v, None
        if isinstance(val, dict):
            ok_flag = val.get("ok") is True
            cnt = val.get("count")
            raw_post = val.get("post_boot_count")
            if ok_flag and isinstance(cnt, int) and not isinstance(cnt, bool) and cnt >= 0:
                if since_boot:
                    if isinstance(raw_post, int) and not isinstance(raw_post, bool) and 0 <= raw_post <= cnt:
                        post_v = raw_post
                    elif cnt == 0:
                        post_v = 0
                    else:
                        post_v = None
                else:
                    post_v = None
                return True, cnt, post_v, None
            return False, None, None, str(val.get("err") or f"{key}_query_failed")
        return False, None, None, f"{key}_missing_or_invalid"

    counts: dict[str, int | None] = {}
    post_counts: dict[str, int | None] = {}
    failed_providers: list[str] = []
    for key in ("whea", "nvlddmkm", "display_4101", "kernel_power_41"):
        ok_p, cnt_p, post_p, err_p = _extract(key)
        counts[key] = cnt_p
        post_counts[key] = post_p
        if not ok_p:
            failed_providers.append(f"{key}:{err_p}")

    if failed_providers:
        return _fail_closed_event_payload(
            window_start_utc=start_iso,
            status="degraded" if any(v is not None for v in counts.values()) else "unavailable",
            error="Incomplete event log health check: " + ", ".join(failed_providers),
            rc=rc,
            counts=counts,
            since_boot=since_boot,
            post_boot_cutoff_utc=post_boot_cutoff_iso,
        )

    total_faults = int(counts["whea"] or 0) + int(counts["nvlddmkm"] or 0) + int(counts["display_4101"] or 0) + int(counts["kernel_power_41"] or 0)
    post_boot_runtime_faults: int | None = None
    boot_window_faults: int | None = None
    post_boot_breakdown: dict[str, int] | None = None
    if since_boot and all(isinstance(post_counts[k], int) for k in ("whea", "nvlddmkm", "display_4101", "kernel_power_41")):
        post_boot_breakdown = {k: int(post_counts[k] or 0) for k in ("whea", "nvlddmkm", "display_4101", "kernel_power_41")}
        post_boot_runtime_faults = sum(post_boot_breakdown.values())
        boot_window_faults = max(0, total_faults - post_boot_runtime_faults)

    status = "healthy" if total_faults == 0 else "degraded"
    return {
        "status": status,
        "healthy": total_faults == 0,
        "fail_closed": False,
        "query_mode": "xpath_utc",
        "window_start_utc": start_iso,
        "checked_at_utc": _utc_now_iso(),
        "providers_checked": list(HARDWARE_EVENT_PROVIDERS),
        "event_ids_checked": {
            k: (list(v) if isinstance(v, list) else v)
            for k, v in HARDWARE_EVENT_IDS_CHECKED.items()
        },
        "whea": counts["whea"],
        "nvlddmkm": counts["nvlddmkm"],
        "display_4101": counts["display_4101"],
        "kernel_power_41": counts["kernel_power_41"],
        "unexpected_restart": counts["kernel_power_41"],
        "total_faults": total_faults,
        "post_boot_grace_seconds": POST_BOOT_GRACE_SECONDS if since_boot else None,
        "post_boot_cutoff_utc": post_boot_cutoff_iso,
        "boot_window_faults": boot_window_faults,
        "post_boot_runtime_faults": post_boot_runtime_faults,
        "post_boot_breakdown": post_boot_breakdown,
        "rc": rc,
        "error": None,
    }


def recent_events():
    """Return 7-day fail-closed Windows hardware event health summary."""
    return query_hardware_event_health(window_days=7, since_boot=False, timeout_s=12.0)


def summarize(inventory):
    providers = inventory.get("providers") or {}
    memory = providers.get("memory", {}).get("data") or {}
    tables = providers.get("cim", {}).get("data") or {}
    def field(section, key):
        rows = (tables.get(section) or {}).get("data") or []
        return rows[0].get(key) if rows else None
    slots = []
    for row in memory.get("slots", []):
        slots.append({k: row.get(k) for k in ("device_locator", "capacity_bytes", "part_number",
                     "memory_type", "configured_speed_raw", "speed_unit", "configured_voltage_mv")})
    return {"processor": field("cpu", "Name"), "board": field("baseboard", "Product"),
            "bios": field("bios", "SMBIOSBIOSVersion"), "revision_bytes": processor_revision(),
            "slots": slots}


class Review:
    def __init__(self, data_dir):
        self.file = Path(data_dir)/"platform-baseline.json"
        self.lock = threading.Lock()
        self.events = _fail_closed_event_payload(
            window_start_utc=(dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat(),
            status="unavailable",
            error="Hardware event log check pending",
        )
        self.last_refresh = None
        self.boot = int(psutil.boot_time())

    def refresh(self):
        try:
            res = recent_events()
            if isinstance(res, dict):
                self.events = res
            else:
                self.events = _fail_closed_event_payload(
                    window_start_utc=(dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat(),
                    status="unavailable",
                    error="Event log reader returned non-dict payload",
                )
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, AttributeError) as exc:
            self.events = _fail_closed_event_payload(
                window_start_utc=(dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat(),
                status="unavailable",
                error=f"Event log refresh failed: {type(exc).__name__}",
            )

    def snapshot(self, inventory, save=False):
        with self.lock:
            if self.last_refresh is None or time.monotonic()-self.last_refresh > 300:
                self.last_refresh = time.monotonic()
                threading.Thread(target=self.refresh, daemon=True).start()
            current = summarize(inventory)
            ready = bool(current["processor"] and current["board"] and current["bios"]
                         and any(row["capacity_bytes"] for row in current["slots"]))
            if save:
                if not ready:
                    raise ValueError("Wait for CPU, board, BIOS and memory inventory before saving")
                atomic(self.file, dict(boot=self.boot, captured=time.time(), hardware=current))
            baseline = None
            error = None
            if self.file.exists():
                try:
                    baseline = json.loads(self.file.read_bytes())
                    if (not isinstance(baseline, dict) or not isinstance(baseline.get("hardware"), dict)
                            or type(baseline.get("boot")) is not int):
                        raise ValueError("Invalid baseline")
                except (OSError, ValueError):
                    baseline = None
                    error = "Baseline unreadable. Save a new baseline after checking the hardware."
            changes = None
            if ready and baseline:
                changes = [key for key, value in current.items() if baseline["hardware"].get(key) != value]
            return {"current": current, "ready": ready, "prior": baseline,
                    "rebooted": bool(baseline and abs(self.boot-baseline.get("boot", self.boot)) > 3),
                    "changes": changes, "events": dict(self.events), "error": error}
