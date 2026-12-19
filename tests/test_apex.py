"""Pure Apex policy tests, with no hardware access or settings changes."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portable_backend"))
from gpu_workloads import APEX, APEX_OFFSETS, OWNER_WORKLOADS, WORKLOADS, apex_limits, select_apex_candidate


class ApexPolicyTests(unittest.TestCase):
    def setUp(self):
        self.limits = [450, 460, 470, 480]
        self.trials = [
            dict(power_limit_w=w, offset_mhz=offset, memory_offset_mhz=0, fan_percent=100,
                 repeat=r, mean_power_w=w-25, power_samples=27, peak_temperature_c=58,
                 result=dict(precision="ai_fp16", correct=True, elapsed_seconds=14.1,
                             iterations=4200, tolerance=.001, relative_error=.00022,
                             prefill_seconds_median=.001, prefill_seconds_p90=.0011,
                             decode_seconds_median=.00025, decode_seconds_p90=.0003,
                             kernel_seconds_median=.003*(1-offset/1000)))
            for w, offset in zip(self.limits, APEX_OFFSETS) for r in range(3)
        ]

    def test_owner_only_and_device_bounds(self):
        self.assertNotIn(APEX, WORKLOADS)
        self.assertEqual(OWNER_WORKLOADS[APEX], "ai_fp16")
        self.assertEqual(apex_limits({"default_w": 450., "limits_w": [150., 480.]}), self.limits)
        for factory, maximum in ((450, 650), (470, 500), (200, 350), (200, 208)):
            limits = apex_limits({"default_w": factory, "limits_w": [90, maximum]})
            self.assertEqual(len(set(limits)), 4)
            self.assertEqual(limits[0], factory)
            self.assertLessEqual(max(limits), min(maximum, 480, factory * 1.07))
        for factory, maximum in ((479, 600), (450, 450), (120, 100), (300, float("nan"))):
            with self.subTest(factory=factory), self.assertRaises(ValueError):
                apex_limits({"default_w": factory, "limits_w": [100, maximum]})

    def test_selection_and_tail_regression(self):
        chosen, summary = select_apex_candidate(self.trials, self.limits)
        self.assertEqual(chosen, 480)
        self.assertEqual(summary[chosen]["core_offset_mhz"], 45)
        self.assertAlmostEqual(summary[chosen]["kernel_speedup"], 1/.955)
        self.trials[-1]["result"]["decode_seconds_p90"] *= 1.06
        self.assertEqual(select_apex_candidate(self.trials, self.limits)[0], 470)
        self.trials[-4]["result"]["kernel_seconds_median"] = .003
        self.assertEqual(select_apex_candidate(self.trials, self.limits)[0], 460)
        for trial in self.trials[3:6]:
            trial["result"]["kernel_seconds_median"] = .00299
        self.assertEqual(select_apex_candidate(self.trials, self.limits)[0], 450)

    def test_missing_duplicate_and_malformed_rows(self):
        for rows in (self.trials[:-1], self.trials + [self.trials[0]]):
            with self.assertRaises(ValueError):
                select_apex_candidate(rows, self.limits)
        for key, value in (("power_samples", 9), ("mean_power_w", float("inf")), ("peak_temperature_c", 75),
                           ("offset_mhz", 30), ("memory_offset_mhz", 5), ("fan_percent", 99),
                           ("power_limit_w", 481), ("precision", "fp32"), ("correct", False),
                           ("kernel_seconds_median", float("nan")), ("prefill_seconds_p90", .0001),
                           ("relative_error", .002), ("elapsed_seconds", 13), ("iterations", 9)):
            rows = deepcopy(self.trials)
            (rows[-1] if key in rows[-1] else rows[-1]["result"])[key] = value
            with self.subTest(field=key), self.assertRaises(ValueError):
                select_apex_candidate(rows, self.limits)


if __name__ == "__main__":
    unittest.main()
