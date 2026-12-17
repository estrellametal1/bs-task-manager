"""Pure policy for the optional local GPU controller. No hardware calls or startup tuning."""
import math
from statistics import median

AI = "AI Work"
FP64 = "Math & Science"
WORKLOADS = {"Gaming": "fp32", FP64: "fp64", AI: "ai_fp16"}
AI_CAPS = (100, 95, 90, 85)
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


def idle_for_sweep(sample):
    """A resident model can own most VRAM even while GPU utilization is zero."""
    total, used = sample.get("vram_total_bytes"), sample.get("vram_used_bytes")
    if not (isinstance(total, (int, float)) and isinstance(used, (int, float))
            and 0 <= used < total and total - used >= 2 * 1024**3 and used < total * .8):
        raise ValueError("Close GPU workloads and release model memory before AI tuning")
    if not 0 <= sample.get("utilization_percent", 101) <= 10:
        raise ValueError("AI tuning needs an idle GPU")


def _positive(v):
    return type(v) in (float, int) and math.isfinite(v) and v > 0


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
