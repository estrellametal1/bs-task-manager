"""Owner-local Task Manager telemetry. Run with the installed Hermes interpreter."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import time

import psutil

INTERVAL = 2.0
ENGINE_COUNTS = ("active_slots", "slots_total", "slots_queued", "requests_total",
                 "decoding_slots", "prefilling_slots", "total_ctx_used", "context_native",
                 "preemptions")
LANE_COUNTS = ("generated", "prompt_tokens", "prefill_done", "reused", "ctx_used", "n_ctx")
LANE_RATES = ("tok_s", "ttft_s", "prompt_ms", "draft_accept_pct")
LANE_STATES = {"processing", "prefill", "prefilling", "decoding", "idle", "loading", "queued"}


def count(value):
    return value if type(value) is int and 0 <= value <= 2**53-1 else None


def rate(value):
    if type(value) is float and math.isfinite(value) and value >= 0:
        return value
    return count(value)


def label(value):
    if isinstance(value, str) and re.fullmatch(r"[\w][\w.+-]{0,95}", value, flags=re.ASCII):
        return value
    return None


def sanitize(doc, now_ms):
    engine = doc.get("external_engine") if isinstance(doc, dict) else None
    available = isinstance(engine, dict) and bool(engine)
    if not available:
        engine = {}
    result = {
        "available": available,
        "sampled_at_ms": count(engine.get("sampled_at_ms")) or
                         (count(doc.get("sampled_at_ms")) if isinstance(doc, dict) else None) or now_ms,
        "written_at_ms": now_ms,
        "aggregate_decode_tok_s": rate(engine.get("aggregate_decode_tok_s")),
        "aggregate_prefill_tok_s": rate(engine.get("aggregate_prefill_tok_s")),
        "slots": [],
    }
    for key in ("model", "service", "engine", "quant", "kv_type"):
        result[key] = label(engine.get(key))
    for key in ("loaded", "loading"):
        result[key] = engine.get(key) if type(engine.get(key)) is bool else None
    for key in ENGINE_COUNTS:
        result[key] = count(engine.get(key))
    slots = engine.get("slots")
    for slot in (slots[:128] if isinstance(slots, list) else []):
        if not isinstance(slot, dict):
            continue
        index = count(slot.get("id"))
        if index is None or index >= 128:
            continue
        state = slot.get("state")
        lane = {
            "id": index,
            "state": state if isinstance(state, str) and state in LANE_STATES else "unknown",
            "is_processing": slot.get("is_processing") if type(slot.get("is_processing")) is bool else None,
        }
        for key in LANE_COUNTS:
            lane[key] = count(slot.get(key))
        for key in LANE_RATES:
            lane[key] = rate(slot.get(key))
        result["slots"].append(lane)
    return result


def atomic_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".ai-", suffix=".tmp",
                                         encoding="utf-8", delete=False)
    temp_path = Path(stream.name)
    try:
        with stream:
            json.dump(value, stream, allow_nan=False, separators=(",", ":"))
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def monitor(parent, read, path):
    while parent.is_running():
        started = time.monotonic()
        try:
            doc = read()
        except Exception:
            doc = None
        if not parent.is_running():
            return
        try:
            atomic_write(path, sanitize(doc, time.time_ns() // 1_000_000))
        except OSError:
            pass  # Retry on the next sample. Readers expire stale files by timestamp.
        try:
            parent.wait(timeout=max(0.2, INTERVAL - (time.monotonic() - started)))
            return
        except psutil.TimeoutExpired:
            pass


def hermes_reader():
    sys.dont_write_bytecode = True
    from hermes_cli.web_routers.local_models import local_models_telemetry
    return local_models_telemetry


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent", required=True, type=int)
    pid = parser.parse_args().parent
    if pid <= 0:
        parser.error("A positive owner PID is required")
    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    path = Path(os.environ["LOCALAPPDATA"]) / "DeusTaskManager" / "ai-telemetry.json"
    monitor(parent, hermes_reader(), path)


if __name__ == "__main__":
    main()
