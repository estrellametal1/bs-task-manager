import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"portable_backend"))
"""Offline broker regression tests. Only simulated probes, child processes and clocks."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import gpu_broker as broker
from gpu_control import GPUControl
from gpu_policy import PRESETS, matches, settings_for_preset
from gpu_workloads import AI, FP64, WORKLOADS, AI_CAPS, REPEATS
from test_suite import FakeGPU


class SimulatedClock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class SimulatedTrial:
    """Simulate warmup, a 14 s marked interval, and delayed result serialization."""
    def __init__(self, args, env, test):
        self.test = test
        self.path = Path(args[-1])
        self.marker = self.path.with_suffix(".active")
        self.precision = args[args.index("--precision")+1]
        self.cap, self.repeat = map(int, self.path.stem.split("_")[-2:])
        self.draw = test.draw.get(self.cap, 300)
        if self.precision == "ai_fp16":
            test.assertEqual(env["CUDA_VISIBLE_DEVICES"], test.gpu.value["uuid"])
            expected = self.cap if self.cap >= 450 else round(450*self.cap/100)
            test.assertEqual(test.gpu.value["power"]["current_w"], expected)
            if self.cap >= 450:
                test.assertEqual(test.gpu.value["core_offset"]["current"], (self.cap-450)*3//2)
                test.assertEqual(test.gpu.value["memory_offset"]["current"], 0)
                test.assertTrue(all(f["policy"] == 1 and f["duty"] == 100
                                    for f in test.gpu.value["fans"]["values"]))
        self.polls = 0
        self.returncode = None
        self.terminated = False
        test.children.append(self)

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        self.polls += 1
        if self.precision == "ai_fp16":
            if self.polls == 4 and self.test.mark:
                self.marker.touch()
            if self.polls == 32:
                self.marker.unlink(missing_ok=True)
            # The 70 W startup/teardown samples must be excluded.
            self.test.gpu.value["power_w"] = self.draw if self.marker.exists() else 70
            if self.polls <= 33:
                return None
        result = {"precision": self.precision, "correct": True, "elapsed_seconds": 14.01,
                  "iterations": 4200, "kernel_seconds_median": .003,
                  "relative_error": .00021, "tolerance": .001,
                  "prefill_seconds_median": .0012, "decode_seconds_median": .000225,
                  "prefill_seconds_p90": .0014, "decode_seconds_p90": .00025}
        if self.cap == 85 and self.repeat == 2:
            # Lower draw, but one bad tail latency in one phase disqualifies it.
            result["decode_seconds_p90"] *= 1.065
        if self.cap >= 450:
            result["kernel_seconds_median"] *= (1-(self.cap-450)*.001)
        result.update(self.test.override)
        self.path.write_text(json.dumps(result), encoding="utf-8")
        self.returncode = 0
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -1

    def wait(self, timeout):
        return self.returncode


class SimulatedSweep(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.gpu = FakeGPU()
        self.gpu.value.update(vram_total_bytes=24*1024**3, vram_used_bytes=2*1024**3)
        self.stock = settings_for_preset("Stock", self.gpu.probe())
        self.spec = {"trial_python": sys.executable, "source_pins": {},
                     "trial_python_sha256": hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest()}
        self.clock = SimulatedClock()
        self.children, self.progress = [], []
        self.draw = {100: 398, 95: 391, 90: 371, 85: 352, 450: 433, 460: 446, 470: 453, 480: 465}
        self.override, self.mark = {}, True
        self.enterContext(patch.object(broker, "time", self.clock))
        self.conflict = self.enterContext(patch.object(broker, "competing_controller", return_value=[]))
        self.alive = self.enterContext(patch.object(broker, "parent_alive", return_value=True))
        self.enterContext(patch.object(broker.subprocess, "Popen",
                                     side_effect=lambda args, **kw: SimulatedTrial(args, kw["env"], self)))

    def sweep(self, profile=AI, publish=None):
        return broker.tune(self.gpu, self.spec, self.directory,
                           {"id": "a"*32, "profile": profile}, publish or self.progress.append)

    def assert_restored(self):
        self.assertTrue(matches(self.stock, self.gpu.probe()))
        self.assertFalse(list(self.directory.glob("*.active")))


class AiTunerTests(SimulatedSweep):
    def test_recommends_only_qualifying_low_draw_cap(self):
        result = self.sweep()
        self.assertEqual(len(result["trials"]), 12)
        self.assertEqual([(t["cap_percent"], t["repeat"]) for t in result["trials"]],
                         [(pct, r) for r in range(REPEATS) for pct in AI_CAPS[r:]+AI_CAPS[:r]])
        for t in result["trials"]:
            self.assertEqual(t["power_samples"], 28)
            self.assertEqual(t["mean_power_w"], self.draw[t["cap_percent"]])
            self.assertEqual(t["offset_mhz"], 0)
        self.assertEqual(result["state"], "CANDIDATE_MEASURED")
        self.assertEqual(result["selected_cap_percent"], 90)
        self.assertFalse(result["cap_results"][85]["within_latency_budget"])
        self.assertEqual(result["settings"], {**self.stock, "power_limit_w": 405})
        self.assertFalse(result["automatically_applied"])
        self.assertTrue(result["stock_restored"])
        self.assertTrue(all(s["total_trials"] == 12 and s["offset_mhz"] == 0 for s in self.progress))
        self.assertEqual(len(list(self.directory.glob("TUNING_*.json"))), 1)
        self.assert_restored()

    def test_no_gain_keeps_stock(self):
        self.draw.update({100: 340, 95: 337, 90: 334, 85: 332})
        report = self.sweep()
        self.assertEqual(report["state"], "NO_CONSISTENT_GAIN")
        self.assertEqual(report["selected_cap_percent"], 100)
        self.assertEqual(report["settings"], self.stock)
        self.assert_restored()

    def test_admission_no_gpu_write(self):
        for key, value in (("vram_used_bytes", 21*1024**3), ("temperature_c", 65),
                           ("utilization_percent", 11), ("vram_total_bytes", None)):
            with self.subTest(field=key), patch.dict(self.gpu.value, {key: value}):
                with self.assertRaises(ValueError):
                    self.sweep()
        self.conflict.return_value = ["MSIAfterburner.exe"]
        with self.assertRaises(ValueError):
            self.sweep()
        self.assertFalse(self.gpu.calls)
        self.assertFalse(self.children)

    def test_no_steady_power_or_wrong_output_fails_closed(self):
        self.mark = False
        with self.assertRaisesRegex(RuntimeError, "power"):
            self.sweep()
        self.mark = True
        self.override["correct"] = False
        with self.assertRaisesRegex(RuntimeError, "correctness"):
            self.sweep()
        self.assert_restored()
        self.assertFalse(list(self.directory.glob("TUNING_*.json")))

    def test_cancel_hot_conflict_exit_or_drift_terminates_trial_and_restores(self):
        def stop(reason):
            def publish(event):
                # Exercise restoration from a reduced cap during the marked interval.
                if event["completed_trials"] != 1 or not self.children[-1].marker.exists():
                    return
                if reason == "cancel":
                    (self.directory/"CANCEL").touch()
                elif reason == "hot":
                    self.gpu.value["temperature_c"] = 75
                elif reason == "conflict":
                    self.conflict.return_value = ["MSIAfterburner.exe"]
                elif reason == "drift":
                    self.gpu.value["power"]["current_w"] = 419
                else:
                    self.alive.return_value = False
            return publish
        for reason in ("cancel", "hot", "conflict", "drift", "exit"):
            with self.subTest(reason=reason):
                with self.assertRaises(RuntimeError):
                    self.sweep(publish=stop(reason))
                self.assertTrue(self.children[-1].terminated)
                self.assert_restored()
                self.assertFalse(list(self.directory.glob("TUNING_*.json")))
                (self.directory/"CANCEL").unlink(missing_ok=True)
                self.alive.return_value, self.conflict.return_value = True, []
                self.gpu.value["temperature_c"] = 39

    def test_cancel_during_cooldown_blocks_next_setting_and_trial(self):
        elapsed = self.clock.sleep
        def cancel_on_cooldown(seconds):
            elapsed(seconds)
            if seconds == 1.25:
                (self.directory/"CANCEL").touch()
        with patch.object(self.clock, "sleep", side_effect=cancel_on_cooldown):
            with self.assertRaisesRegex(RuntimeError, "cancel"):
                self.sweep()
        self.assertEqual(len(self.children), 1)
        self.assertFalse(any(k == "power" and v != 450 for k, v in self.gpu.calls))
        self.assert_restored()

    def test_restore_failure_requires_recovery(self):
        for error in (RuntimeError("forced restore failure"), None):
            # A silent no-op leaves the fake card at the final reduced cap.
            with self.subTest(error=error), patch.object(broker, "write_settings", side_effect=error):
                self.gpu = FakeGPU()
                self.gpu.value.update(vram_total_bytes=24*1024**3, vram_used_bytes=2*1024**3)
                with self.assertRaises(broker.RecoveryRequired):
                    self.sweep()
                self.assertFalse(matches(self.stock, self.gpu.probe()))
                self.assertFalse(list(self.directory.glob("TUNING_*.json")))

    def test_incomplete_timing_or_invalid_phase_rejected(self):
        for field, value in (("elapsed_seconds", 8), ("decode_seconds_median", float("nan")),
                             ("prefill_seconds_p90", 0)):
            with self.subTest(field=field):
                self.override = {field: value}
                with self.assertRaises(ValueError):
                    self.sweep()
                self.assert_restored()
                self.assertFalse(list(self.directory.glob("TUNING_*.json")))

    def test_profiles_and_aliases(self):
        self.assertEqual(set(WORKLOADS), {"Gaming", "Math & Science", "AI Work"})
        self.assertEqual(settings_for_preset(AI, self.gpu.probe()), self.stock)
        self.assertFalse({"Math", "Science"} & set(PRESETS))
        for old in ("Math", "Science", FP64):
            with self.subTest(alias=old):
                self.assertEqual(settings_for_preset(old, self.gpu.probe()), self.stock)
                report = self.sweep(profile=old)
                self.assertEqual(report["profile"], FP64)
                self.assertEqual(report["precision"], "fp64")
                self.assert_restored()

    def test_bridge_queues_canonical_names_only(self):
        control = GPUControl()
        control.directory = self.directory
        broker.atomic(self.directory/"SPEC.json", {"token": "fixture"})
        with patch.object(control, "snapshot", return_value={"controller": {"state": "READY"}}), \
                patch("gpu_control.competing_controller", return_value=[]):
            for name in ("Math", "Science", FP64, AI):
                command = {"action":"tune", "profile":name, "acknowledge_risk":True}
                self.assertEqual(control.request(command)["state"], "QUEUED")
                queued = json.loads((self.directory/"REQUEST.json").read_bytes())
                self.assertEqual(queued["profile"], AI if name == AI else FP64)
                control.last_request = None
            for name in ("Stock", "Quiet", "Developing", "Unknown"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    control.request({"action":"tune", "profile":name, "acknowledge_risk":True})
            with self.assertRaises(ValueError):
                control.request({"action":"tune", "profile":AI})


if __name__ == "__main__":
    unittest.main()
