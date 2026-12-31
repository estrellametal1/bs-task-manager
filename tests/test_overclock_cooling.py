"""No hardware: every OC entry point verifies full fans before numeric writes."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portable_backend"))

import gpu_broker as broker
import test_go_cooling as cooling_fixture
from test_gpu_ai_work import SimulatedSweep


class OverclockCoolingTests(SimulatedSweep):
    session = cooling_fixture.CoolingTests.session

    def record_operations(self):
        operations = []
        probe, fans = self.gpu.probe, self.gpu.set_fans
        power, offset = self.gpu.set_power, self.gpu.set_offset

        def read():
            value = probe()
            operations.append(("read", broker.fan_targets(value, True)))
            return value

        def set_fans(duty):
            operations.append(("fans", duty))
            return fans(duty)

        def set_power(watts):
            operations.append(("power", watts))
            return power(watts)

        def set_offset(name, value):
            operations.append((name, value))
            return offset(name, value)

        self.gpu.probe, self.gpu.set_fans = read, set_fans
        self.gpu.set_power, self.gpu.set_offset = set_power, set_offset
        return operations

    def assert_full_fans_before_numeric(self, operations):
        numeric = next(i for i, row in enumerate(operations)
                       if row[0] in broker.NUMERIC or row[0] == "power")
        first_fan = operations.index(("fans", 100))
        self.assertLess(first_fan, numeric)
        self.assertIn(("read", True), operations[first_fan + 1:numeric])

    def test_gaming_sweep_takes_full_fans_and_retains_go(self):
        operations = self.record_operations()
        result, = self.session([(0, "tune", {"profile": "Gaming"})])
        self.assertEqual(len(self.children), 12)
        self.assertTrue(result["go_cooling"])
        self.assertIsNone(result["manual_lease_expires"])
        self.assert_full_fans_before_numeric(operations)
        # Only controller exit returns the fans to Auto.
        self.assertEqual(self.gpu.calls.count(("fans", None)), 1)
        self.assertEqual(self.gpu.calls[-1], ("fans", None))

    def test_apex_replaces_curve_before_stock_preparation(self):
        operations = self.record_operations()
        curve = [[40, 50], [60, 62], [74, 80], [79, 100]]
        curved, measured = self.session([
            (0, "fan_curve", {"settings": curve}),
            (3, "tune", {"profile": "Apex", "acknowledge_upper_power": True,
                          "prepare_stock": True}),
        ])
        self.assertIsNotNone(curved["fan_curve"])
        self.assertEqual(measured["state"], "CANDIDATE_MEASURED")
        self.assertTrue(measured["go_cooling"])
        self.assertIsNone(measured["fan_curve"])
        self.assertIsNone(measured["manual_lease_expires"])
        self.assert_full_fans_before_numeric(operations)
        self.assertEqual(self.gpu.calls.count(("fans", None)), 1)

    def test_positive_apply_automatically_verifies_full_fans(self):
        operations = self.record_operations()
        result, = self.session([(0, "apply", {"settings": {
            **self.stock, "core_offset_mhz": 30, "memory_offset_mhz": 25,
        }})])
        self.assertEqual(result["state"], "APPLIED_READBACK_VERIFIED")
        self.assertTrue(result["go_cooling"])
        self.assertEqual(result["settings"]["fan_percent"], 100)
        self.assertIsNone(result["manual_lease_expires"])
        self.assert_full_fans_before_numeric(operations)

    def test_failed_fan_readback_prevents_overclock_numeric_writes(self):
        original = self.gpu.set_fans

        def partial(duty):
            original(duty)
            if duty:
                self.gpu.value["fans"]["values"][1]["policy"] = 0

        self.gpu.set_fans = partial
        result, = self.session([(0, "apply", {"settings": {
            **self.stock, "core_offset_mhz": 30,
        }})])
        self.assertEqual(result["state"], "FAILED")
        self.assertIn("100% GPU fan control was not verified", result["error"])
        self.assertFalse(result["go_cooling"])
        self.assertEqual(self.gpu.calls, [("fans", 100), ("fans", None)])
        self.assertFalse(self.children)

    def test_invalid_apply_does_not_take_fans(self):
        result, = self.session([(0, "apply", {"settings": {
            **self.stock, "core_offset_mhz": 999,
        }})])
        self.assertEqual(result["state"], "FAILED")
        self.assertFalse(self.gpu.calls)

    def test_apex_missing_upper_consent_does_not_take_fans(self):
        result, = self.session([(0, "tune", {"profile": "Apex"})])
        self.assertEqual(result["state"], "FAILED")
        self.assertFalse(self.gpu.calls)

    def test_efficiency_sweep_does_not_enable_go(self):
        result, = self.session([(0, "tune", {"profile": "AI Work"})])
        self.assertEqual(len(self.children), 12)
        self.assertFalse(result["go_cooling"])
        self.assertNotIn(("fans", 100), self.gpu.calls)

    def test_stock_preset_does_not_enable_go(self):
        result, = self.session([(0, "preset", {"profile": "Stock"})])
        self.assertEqual(result["state"], "APPLIED_READBACK_VERIFIED")
        self.assertFalse(result["go_cooling"])
        self.assertNotIn(("fans", 100), self.gpu.calls)
