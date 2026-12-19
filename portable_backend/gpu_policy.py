"""Bounded settings. Only the explicit, measured Apex workflow can raise factory power."""
import math
from gpu_workloads import AI, APEX, APEX_OFFSETS, FP64, WORKLOADS, apex_limits, canonical_profile

PRESETS = {
    "Stock": {"description": "Factory clocks and power. Keeps GO cooling when active.", "power_fraction": 1.0},
    "Gaming": {"description": "Stock until a measured FP32 candidate is explicitly applied; not an FPS guarantee.", "workload": "fp32", "power_fraction": 1.0},
    "Developing": {"description": "Stock clocks, 80% factory power budget; proposed responsiveness policy, not benchmarked.", "power_fraction": .8},
    FP64: {"description": "Stock settings for double-precision work. FP64 results are advisory.", "workload": WORKLOADS[FP64], "power_fraction": 1.0},
    AI: {"description": "Stock clocks and full factory power for AI work. Keeps GO cooling when active.", "workload": WORKLOADS[AI], "power_fraction": 1.0},
    "Quiet": {"description": "Stock clocks and 70% factory power. Select Firmware Auto to end GO cooling.", "power_fraction": .7},
}


def settings_for_preset(name, probe):
    name = canonical_profile(name)
    if name not in PRESETS:
        raise ValueError("Unknown preset")
    power = probe["power"]
    return {"core_offset_mhz": 0, "memory_offset_mhz": 0,
            "power_limit_w": max(power["limits_w"][0], round(power["default_w"] * PRESETS[name]["power_fraction"])),
            "fan_mode": "automatic"}


def with_cooling(settings, go):
    return {**settings, "fan_mode": "manual", "fan_percent": 100} if go else settings


def apex_for_probe(probe):
    """Apex needs all four supported clock/power pairs and full-duty cooling."""
    try:
        limits = apex_limits(probe["power"])
        low, high = probe["fans"]["limits_percent"]
        if (not probe.get("available") or not probe.get("uuid") or not probe.get("driver")
                or not 0 <= low <= 100 <= high or not probe["fans"]["values"]
                or any(f["policy"] not in (0, 1) for f in probe["fans"]["values"])
                or not probe["core_offset"]["min"] <= 0 < APEX_OFFSETS[-1] <= probe["core_offset"]["max"]
                or not probe["memory_offset"]["min"] <= 0 <= probe["memory_offset"]["max"]):
            return []
        current_settings(probe)
        return limits
    except (ValueError, KeyError, TypeError, OverflowError):
        return []


def apex_authority(job, probe, report=None):
    """The broker supplies its in-memory last result. Never trust a client-sent wattage."""
    tune = job.get("action") == "tune" and job.get("profile") == APEX
    if not tune and "acknowledge_upper_power" not in job:
        return None
    if (job.get("acknowledge_upper_power") is not True or job.get("acknowledge_risk") is not True
            or job.get("profile", APEX) != APEX or job.get("action") not in ("apply", "tune")):
        raise ValueError("Apex requires separate confirmation of above-factory power")
    limits = apex_for_probe(probe)
    if not limits:
        raise ValueError("Apex power and full GPU fan readback required")
    if tune:
        if "settings" in job or job.get("profile") != APEX:
            raise ValueError("Choose the dedicated Apex workload")
        return limits
    if (not report or report.get("state") != "CANDIDATE_MEASURED" or report.get("profile") != APEX
            or report.get("stock_restored") is not True or report.get("uuid") != probe["uuid"]
            or report.get("driver") != probe["driver"] or report.get("selected_power_w") not in limits[1:]):
        raise ValueError("Measure an Apex gain on this device before applying it")
    stock = settings_for_preset("Stock", probe)
    watts = report["selected_power_w"]
    offset = APEX_OFFSETS[limits.index(watts)]
    expected = {**stock, "power_limit_w": watts, "core_offset_mhz": offset}
    baseline = with_cooling(stock, report.get("go_cooling") is True)
    if (not matches(baseline, probe) or report.get("selected_core_offset_mhz") != offset or report.get("settings") != expected
            or job.get("settings") not in (expected, {**expected, "fan_mode": "manual", "fan_percent": 100})):
        raise ValueError("Apex requires stock readback and the exact measured candidate")
    return watts


def validate_settings(value, probe, *, apex_w=None):
    if not isinstance(value, dict):
        raise ValueError("Settings must be an object")
    required = {"core_offset_mhz", "memory_offset_mhz", "power_limit_w", "fan_mode"}
    if set(value) not in (required, required | {"fan_percent"}):
        raise ValueError("Only clock offsets, bounded power and GPU fans are accepted")
    out = dict(value)
    for field, cap, floor, ceiling in [("core_offset_mhz", "core_offset", -250, 150),
                                       ("memory_offset_mhz", "memory_offset", -500, 500)]:
        v = value[field]
        if type(v) is not int or cap not in probe:
            raise ValueError(f"{field}: unsupported or not an integer")
        info = probe[cap]
        if not max(floor, info["min"]) <= v <= min(ceiling, info["max"]):
            raise ValueError(f"{field}: outside conservative application/driver bounds")
    w = value["power_limit_w"]
    if type(w) not in (int, float) or not math.isfinite(w) or "power" not in probe:
        raise ValueError("Invalid power limit")
    power = probe["power"]
    if apex_w is not None:
        limits = apex_for_probe(probe)
        if (w != apex_w or apex_w not in limits or value["core_offset_mhz"] != APEX_OFFSETS[limits.index(w)]
                or value["memory_offset_mhz"] != 0 or value.get("fan_percent", 100) != 100):
            raise ValueError("Apex requires the measured power and clock pair, stock memory and automatic or 100% fans")
    elif not power["limits_w"][0] <= w <= min(power["limits_w"][1], power["default_w"]):
        raise ValueError("Power must remain within driver bounds and at/below factory default")
    if value["fan_mode"] not in {"automatic", "manual"}:
        raise ValueError("Use firmware automatic or fixed manual GPU fans")
    if value["fan_mode"] == "manual":
        v = value.get("fan_percent")
        if type(v) is not int or "fans" not in probe:
            raise ValueError("Manual fans require a supported integer duty")
        low, high = probe["fans"]["limits_percent"]
        if not max(50, low) <= v <= min(100, high):
            raise ValueError("Manual fan duty must be at least 50% and within firmware bounds")
    elif "fan_percent" in value:
        raise ValueError("Automatic fans must not specify manual duty")
    return out


def current_settings(probe):
    fans = probe["fans"]["values"]
    # Different policies/duties cannot be faithfully restored through this all-fans UI.
    if not fans or len({f["policy"] for f in fans}) != 1:
        raise ValueError("Mixed/unknown GPU fan policies; reconcile another controller first")
    manual = fans[0]["policy"] == 1
    if manual and len({f.get("target_duty", f["duty"]) for f in fans}) != 1:
        raise ValueError("Unequal manual GPU fans; restore firmware control first")
    value = {"core_offset_mhz": probe["core_offset"]["current"],
             "memory_offset_mhz": probe["memory_offset"]["current"],
             "power_limit_w": probe["power"]["current_w"], "fan_mode": "manual" if manual else "automatic"}
    if manual:
        value["fan_percent"] = fans[0].get("target_duty", fans[0]["duty"])
    return value


def matches(settings, probe):
    actual = current_settings(probe)
    return all(abs(actual[k]-v) <= .5 if isinstance(v, (int, float)) else actual[k] == v
               for k, v in settings.items())


def write_settings(gpu, settings):
    gpu.set_fans(None if settings["fan_mode"] == "automatic" else settings["fan_percent"])
    gpu.set_power(settings["power_limit_w"])
    gpu.set_offset("core_offset_mhz", settings["core_offset_mhz"])
    gpu.set_offset("memory_offset_mhz", settings["memory_offset_mhz"])


def apply_transaction(gpu, settings, *, apex_w=None):
    before = gpu.probe()
    validated = validate_settings(settings, before, apex_w=apex_w)
    previous = current_settings(before)
    try:
        write_settings(gpu, validated)
        after = gpu.probe()
        if not matches(validated, after):
            raise RuntimeError("Driver readback differs from requested settings")
        return {"state": "APPLIED_READBACK_VERIFIED", "before": before, "after": after, "settings": validated}
    except Exception as error:
        rollback = {"state": "ROLLBACK_FAILED"}
        try:
            write_settings(gpu, previous)
            back = gpu.probe()
            rollback = {"state": "ROLLED_BACK" if matches(previous, back) else "ROLLBACK_READBACK_MISMATCH", "readback": back}
        except Exception as second:
            rollback["error"] = str(second)
            try:
                gpu.set_fans(None)
            except Exception:
                pass
        return {"state": "FAILED", "error": str(error), "before": before, "rollback": rollback}


def curve_duty(points, probe):
    """Validate a complete curve and interpolate the requested integer duty."""
    import math
    if not isinstance(points, list) or not 2 <= len(points) <= 8:
        raise ValueError("A curve needs two to eight temperature and duty pairs")
    fans = probe.get("fans") or {}
    bounds = fans.get("limits_percent")
    if (not isinstance(bounds, (tuple,list)) or len(bounds) != 2 or
            not all(type(v) in (int,float) and math.isfinite(v) for v in bounds) or
            not 0 <= bounds[0] <= 100 <= bounds[1] or not fans.get('values')):
        raise ValueError("GPU fan target limits unavailable")
    prev_t, prev_d = 19, max(50, bounds[0])
    for pair in points:
        if type(pair) is not list or len(pair) != 2 or any(type(v) is not int for v in pair):
            raise ValueError("Use integer temperature and duty pairs")
        t, d = pair
        if not (prev_t < t <= 79 and prev_d <= d <= 100):
            raise ValueError("Require increasing temperatures and nondecreasing supported fan speeds")
        if t >= 75 and d < 90:
            raise ValueError("Raise high temperature cooling")
        prev_t, prev_d = pair
    if points[0][0] > 50 or prev_d != 100:
        raise ValueError("Start at or below 50 C and reach full duty by 79 C")
    temp = probe.get("temperature_c")
    if type(temp) not in (float,int) or not 0 < temp < 80:
        raise ValueError("Curve requires a current GPU temperature below 80 C")
    def target(at):
        if at <= points[0][0]:
            return points[0][1]
        for (x,y),(nx,ny) in zip(points,points[1:]):
            if at <= nx:
                return math.ceil(y+(ny-y)*(at-x)/(nx-x))
        return 100
    if target(74) < 80:
        raise ValueError("Curve must reach at least 80% by 74 C")
    return target(temp)
