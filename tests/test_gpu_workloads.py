"""Hardware-free regression tests for workload selection and power measurements."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portable_backend"))
from gpu_workloads import (AI, FP64, AI_CAPS, PHASES, WORKLOADS, canonical_profile,
                           ai_limits, idle_for_sweep, select_ai_candidate)


class WorkloadTests(unittest.TestCase):
    def setUp(self):
        self.trials = [
            dict(cap_percent=cap, repeat=i, power_samples=21, mean_power_w=4*cap,
                 result=dict(precision="ai_fp16", correct=True, elapsed_seconds=14,
                             **{k: 1.0 for k in PHASES}))
            for cap in AI_CAPS for i in range(3)
        ]

    def test_names_and_compatibility(self):
        self.assertEqual(list(WORKLOADS), ["Gaming", "Math & Science", "AI Work"])
        for alias in ("Math", "Science", FP64):
            self.assertEqual(WORKLOADS[canonical_profile(alias)], "fp64")
        self.assertEqual(WORKLOADS[AI], "ai_fp16")

    def test_factory_limit_and_lower_bounds(self):
        caps = ai_limits({"default_w": 450, "limits_w": [150, 480]})
        self.assertEqual(caps[100], 450)
        self.assertEqual(caps[90], 405)
        with self.assertRaises(ValueError):
            ai_limits({"default_w": 450, "limits_w": [420, 480]})

    def test_loaded_model_or_busy_means_no_sweep(self):
        for used, busy in [(21, 0), (1, 91)]:
            with self.assertRaises(ValueError):
                idle_for_sweep(dict(vram_used_bytes=used*1024**3, vram_total_bytes=24*1024**3,
                                    utilization_percent=busy))

    def test_measured_draw_wins_over_lowest_cap(self):
        self.trials[-3]["mean_power_w"] = self.trials[-2]["mean_power_w"] = 380
        self.assertEqual(select_ai_candidate(self.trials)[0], 90)
        for trial in self.trials:
            trial["mean_power_w"] = 400
        self.assertEqual(select_ai_candidate(self.trials)[0], 100)

    def test_any_slow_phase_rejects_candidate(self):
        for phase in PHASES:
            self.trials[-1]["result"][phase] = 1.06
            self.assertEqual(select_ai_candidate(self.trials)[0], 90, phase)
            self.trials[-1]["result"][phase] = 1
        self.assertEqual(select_ai_candidate(self.trials)[0], 85)

    def test_missing_bad_or_duplicate_evidence_rejected(self):
        for bad in (self.trials[:-1], self.trials + [self.trials[0]],
                    [*self.trials[:-1], dict(self.trials[-1], power_samples=0)]):
            with self.assertRaises(ValueError):
                select_ai_candidate(bad)
        self.trials[0]["result"]["correct"] = False
        with self.assertRaises(ValueError):
            select_ai_candidate(self.trials)
