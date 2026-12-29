"""Pure policy for the optional local GPU controller. No hardware calls or startup tuning."""
import math
from statistics import median

AI = "AI Work"
APEX = "Apex"
FP64 = "Math & Science"
WORKLOADS = {"Gaming": "fp32", FP64: "fp64", AI: "ai_fp16"}
OWNER_WORKLOADS = {**WORKLOADS, APEX: "ai_fp16"}
APEX_OFFSETS = (0, 15, 30, 45)
AI_CAPS = (100, 95, 90, 85)
IDLE_PSTATES = frozenset({"P8", "P10", "P12"})
PHASES = ("prefill_seconds_median", "decode_seconds_median",
          "prefill_seconds_p90", "decode_seconds_p90")
REPEATS = 3


def canonical_profile(name):
    if not isinstance(name, str):
        raise ValueError("Missing GPU profile")
    return FP64 if name in ("Science", "Math") else name


def ai_limits(power):
    """Compute distinct whole-watt limits within firmware constraints."""
    default = power["default_w"]
    low, high = power["limits_w"]
    caps = {pct: round(default * pct / 100) for pct in AI_CAPS}
    if len(set(caps.values())) != len(caps) or not low <= min(caps.values()) <= max(caps.values()) <= min(default, high):
        raise ValueError("This device does not support all four AI power ceilings")
    return caps


def _positive(v):
    return type(v) in (float, int) and math.isfinite(v) and v > 0


def _valid_utilization(sample):
    if not isinstance(sample, dict):
        return None
    util = sample.get("utilization_percent")
    if isinstance(util, bool) or not isinstance(util, (int, float)) or not math.isfinite(util) or not 0 <= util <= 100:
        return None
    return util


def _power_w_ok(sample, cap=None):
    if "power_w" not in sample or sample["power_w"] is None:
        return True
    p = sample["power_w"]
    if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or p <= 0:
        return False
    if cap is not None and p > cap:
        return False
    return True


def is_idle_utilization(sample):
    """Fail-closed idle check; permits WDDM desktop compositor spikes in P8/P10/P12 at low board power."""
    util = _valid_utilization(sample)
    if util is None:
        return False
    pstate = sample.get("pstate")
    if pstate in IDLE_PSTATES:
        power_obj = sample.get("power")
        raw_default = power_obj.get("default_w") if isinstance(power_obj, dict) else None
        default_w = float(raw_default) if _positive(raw_default) else 450.0
        if not _power_w_ok(sample, cap=max(90.0, 0.25 * default_w)):
            return False
        return 0 <= util <= 60
    if not _power_w_ok(sample):
        return False
    return 0 <= util <= 10


def idle_for_sweep(sample):
    """A resident model can own most VRAM even while GPU utilization is zero."""
    total, used = sample.get("vram_total_bytes"), sample.get("vram_used_bytes")
    if (isinstance(total, bool) or isinstance(used, bool)
            or not isinstance(total, (int, float)) or not isinstance(used, (int, float))
            or not math.isfinite(total) or not math.isfinite(used)
            or not (0 <= used < total and total - used >= 2 * 1024**3 and used < total * .8)):
        raise ValueError("Close GPU workloads and release model memory before AI tuning")
    if not is_idle_utilization(sample):
        raise ValueError("AI tuning needs an idle GPU")


def apex_limits(power):
    """Four whole-watt points from factory up to the lowest permitted ceiling."""
    default = power["default_w"]
    low, high = power["limits_w"]
    if not all(_positive(n) for n in (default, low, high)) or default != int(default) or not low <= default <= high:
        raise ValueError("Invalid Apex power limits")
    start = int(default)
    end = min(int(high), 480, start * 107 // 100, start + 30)
    if end - start < 3:
        raise ValueError("Apex requires four distinct supported power ceilings")
    return [start + round(i * (end - start) / 3) for i in range(4)]


def select_apex_candidate(trials, limits):
    """Require repeatable throughput improvement with bounded prefill and decode latency."""
    if len(limits) != 4 or list(limits) != apex_limits({"default_w": limits[0], "limits_w": [1, limits[-1]]}):
        raise ValueError("Invalid Apex plan")
    rows = {}
    for trial in trials:
        result = trial.get("result")
        watts, repeat = trial.get("power_limit_w"), trial.get("repeat")
        if (type(watts) is not int or watts not in limits or type(repeat) is not int
                or repeat not in range(REPEATS) or (watts, repeat) in rows
                or trial.get("offset_mhz") != APEX_OFFSETS[limits.index(watts)]
                or trial.get("memory_offset_mhz") != 0 or trial.get("fan_percent") != 100):
            raise ValueError("Duplicate or inconsistent Apex trial")
        if (not isinstance(result, dict) or result.get("correct") is not True
                or result.get("precision") != "ai_fp16" or type(result.get("iterations")) is not int
                or result["iterations"] < 10 or not _positive(result.get("elapsed_seconds"))
                or not 14 <= result["elapsed_seconds"] <= 45
                or not _positive(result.get("tolerance")) or result["tolerance"] > .001
                or type(result.get("relative_error")) not in (float, int)
                or not 0 <= result["relative_error"] <= result["tolerance"]):
            raise ValueError("Incomplete or incorrect Apex result")
        if (not all(_positive(result.get(k)) for k in (*PHASES, "kernel_seconds_median"))
                or any(result[p + "_seconds_p90"] < result[p + "_seconds_median"] for p in ("prefill", "decode"))):
            raise ValueError("Invalid Apex kernel or phase timings")
        if (not _positive(trial.get("mean_power_w")) or type(trial.get("power_samples")) is not int
                or trial["power_samples"] < 10 or not _positive(trial.get("peak_temperature_c"))
                or trial["peak_temperature_c"] >= 75):
            raise ValueError("Missing Apex power or temperature evidence")
        rows[watts, repeat] = trial
    if len(rows) != len(limits) * REPEATS:
        raise ValueError("Incomplete Apex power sweep")
    base, summary = limits[0], {}
    reference = [rows[base, i]["result"] for i in range(REPEATS)]
    baseline = [r["kernel_seconds_median"] for r in reference]
    for watts in limits:
        group = [rows[watts, i] for i in range(REPEATS)]
        times = [t["result"]["kernel_seconds_median"] for t in group]
        ratios = {k: max(t["result"][k] / reference[i][k] for i, t in enumerate(group)) for k in PHASES}
        gain = median(baseline) / median(times)
        if not all(math.isfinite(x) for x in (gain, *ratios.values())):
            raise ValueError("Invalid Apex ratios")
        within = max(ratios.values()) <= 1.05
        summary[watts] = {
            "core_offset_mhz": APEX_OFFSETS[limits.index(watts)],
            "mean_power_w_median": median(t["mean_power_w"] for t in group),
            "kernel_seconds_median": median(times), "kernel_speedup": gain,
            "worst_time_ratios": ratios, "within_latency_budget": within,
            "eligible": within and gain >= 1.01 and all(t < baseline[i] for i, t in enumerate(times)),
        }
    chosen = min((w for w in limits if summary[w]["eligible"]),
                 key=lambda w: (summary[w]["kernel_seconds_median"], w), default=base)
    return chosen, summary


def select_ai_candidate(trials):
    """Only choose a lower cap if BOTH phases hold up against all stock repeats."""
    rows = {}
    for trial in trials:
        result = trial["result"]
        key = (trial["cap_percent"], trial["repeat"])
        if key in rows or result.get("correct") is not True or result.get("precision") != "ai_fp16":
            raise ValueError("Duplicate or invalid AI trial")
        if not all(_positive(result.get(k)) for k in PHASES):
            raise ValueError("Missing AI phase timings")
        if not _positive(result.get("elapsed_seconds")) or result["elapsed_seconds"] < 13:
            raise ValueError("Incomplete sustained AI trial")
        if not _positive(trial.get("mean_power_w")) or trial.get("power_samples", 0) < 10:
            raise ValueError("Insufficient board power readings")
        rows[key] = trial
    if set(rows) != {(cap, i) for cap in AI_CAPS for i in range(REPEATS)}:
        raise ValueError("Incomplete AI power sweep")
    summary = {}
    for cap in AI_CAPS:
        group = [rows[cap, i] for i in range(REPEATS)]
        ratios = {phase: max(t["result"][phase] / rows[100, i]["result"][phase]
                             for i, t in enumerate(group)) for phase in PHASES}
        summary[cap] = {
            "mean_power_w_median": median(t["mean_power_w"] for t in group),
            "worst_time_ratios": ratios,
            "within_latency_budget": all(r <= (1.05 if phase.endswith("p90") else 1.03)
                                         for phase, r in ratios.items()),
        }
    base_w = summary[100]["mean_power_w_median"]
    eligible = [cap for cap in AI_CAPS[1:] if summary[cap]["within_latency_budget"]
                and summary[cap]["mean_power_w_median"] <= .97 * base_w]
    chosen = min(eligible, key=lambda cap: (summary[cap]["mean_power_w_median"], cap), default=100)
    return chosen, summary
